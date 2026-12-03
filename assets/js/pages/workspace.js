import * as pdfjsLib from "../../../vendor/pdfjs/pdf.min.mjs";
import {
  apiFetch,
  escapeHtml,
  formatTime,
  getFirstDiffLineNumber,
  renderGitHubDiffTableHtml,
  showToast,
} from "../lib/api.js?v=2";
import { initSettingsModal } from "../components/settings_modal.js";

pdfjsLib.GlobalWorkerOptions.workerSrc = "./vendor/pdfjs/pdf.worker.min.mjs";

const params = new URLSearchParams(window.location.search);
const projectId = params.get("id") || "";

// DOM references
const pdfViewer = document.getElementById("pdfViewer");
const emptyPdfState = document.getElementById("emptyPdfState");
const previewModeBanner = document.getElementById("previewModeBanner");
const bannerConfigTexBtn = document.getElementById("bannerConfigTexBtn");
const zoomOutBtn = document.getElementById("zoomOutBtn");
const zoomInBtn = document.getElementById("zoomInBtn");
const fitWidthBtn = document.getElementById("fitWidthBtn");
const pdfZoomLabel = document.getElementById("pdfZoomLabel");
const pageNumberInput = document.getElementById("pageNumberInput");
const pageTotalLabel = document.getElementById("pageTotalLabel");
const openVscodeBtn = document.getElementById("openVscodeBtn");
const compileBtn = document.getElementById("compileBtn");
const settingsBtn = document.getElementById("settingsBtn");
const downloadPdfBtn = document.getElementById("downloadPdfBtn");
const paneResizer = document.getElementById("paneResizer");

const projectTitleEl = document.getElementById("projectTitle");
const compileStatusBadge = document.getElementById("compileStatusBadge");
const tabPendingBadge = document.getElementById("tabPendingBadge");

const annotationsScroll = document.getElementById("annotationsScroll");
const annotationsList = document.getElementById("annotationsList");
const appliedBatchActions = document.getElementById("appliedBatchActions");
const diffPreviewHost = document.getElementById("diffPreviewHost");
const aiThinkingHost = document.getElementById("aiThinkingHost");
const annCountNodes = {
  pending: document.querySelector('[data-ann-count="pending"]'),
  applied: document.querySelector('[data-ann-count="applied"]'),
};
const aiComposer = document.getElementById("aiComposer");
const globalInstructionInput = document.getElementById("globalInstructionInput");
const autoCompileToggle = document.getElementById("autoCompileToggle");
const previewBeforeApplyToggle = document.getElementById("previewBeforeApplyToggle");
const composerModelSelect = document.getElementById("composerModelSelect");
const sendToAiBtn = document.getElementById("sendToAiBtn");
const sendToAiBtnText = document.getElementById("sendToAiBtnText");

const sourceFileSelect = document.getElementById("sourceFileSelect");
const sourceSaveBtn = document.getElementById("sourceSaveBtn");
const sourceSaveCompileBtn = document.getElementById("sourceSaveCompileBtn");
const sourceLineGutter = document.getElementById("sourceLineGutter");
const sourceCodeEditor = document.getElementById("sourceCodeEditor");

const compileMainTexSelect = document.getElementById("compileMainTexSelect");
const compileEngineSelect = document.getElementById("compileEngineSelect");
const compileTabRunBtn = document.getElementById("compileTabRunBtn");
const aiFixCompileBtn = document.getElementById("aiFixCompileBtn");
const compileErrorsBox = document.getElementById("compileErrorsBox");
const compileErrorsList = document.getElementById("compileErrorsList");
const compileTimeLabel = document.getElementById("compileTimeLabel");
const compileLogPre = document.getElementById("compileLogPre");

const historyScroll = document.getElementById("historyScroll");

const mainDiffViewer = document.getElementById("mainDiffViewer");
const mainDiffTitle = document.getElementById("mainDiffTitle");
const mainDiffMeta = document.getElementById("mainDiffMeta");
const mainDiffOpenSourceBtn = document.getElementById("mainDiffOpenSourceBtn");
const mainDiffRollbackBtn = document.getElementById("mainDiffRollbackBtn");
const mainDiffCloseBtn = document.getElementById("mainDiffCloseBtn");
const mainDiffFileTabs = document.getElementById("mainDiffFileTabs");
const mainDiffBody = document.getElementById("mainDiffBody");

const boxCommentPopover = document.getElementById("boxCommentPopover");
const popoverTitle = document.getElementById("popoverTitle");
const popoverPageLabel = document.getElementById("popoverPageLabel");
const popoverSourceBadge = document.getElementById("popoverSourceBadge");
const popoverExcerpt = document.getElementById("popoverExcerpt");
const popoverCommentInput = document.getElementById("popoverCommentInput");
const popoverCancelBtn = document.getElementById("popoverCancelBtn");
const popoverSaveBtn = document.getElementById("popoverSaveBtn");
const popoverDeleteBtn = document.getElementById("popoverDeleteBtn");
const popoverCloseBtn = document.getElementById("popoverCloseBtn");

const selectionMenu = document.getElementById("selectionMenu");
const selectionAnnotateBtn = document.getElementById("selectionAnnotateBtn");
const selectionLocateBtn = document.getElementById("selectionLocateBtn");

// State
let project = null;
let pdfDoc = null;
let pdfZoom = 1.0;
let renderedPdfZoom = 1.0;
let pdfRenderSeq = 0;
let zoomRenderTimer = null;
let annFilter = "pending";
let activeAnnotationId = "";
let currentSourcePath = "";
let sourceHighlightRange = null;
let pendingDraftBox = null; // { page, rect, extractedText, thumbnailBase64, sourceFile, sourceLineStart, sourceLineEnd, sourceConfidence, color, editId? }
let pendingDiffPreview = null; // response from dryRun=true
let pendingTextSelection = null; // { page, rect, text }
let isCompiling = false;
let isAiRunning = false;
let aiThinkingState = null;
let aiAbortController = null;
let aiThinkingEntrySeq = 0;
let popoverDragState = null;
const annRecordOpenState = new Map();
const batchStorageKey = `latexlantern:applied-batches:${projectId}`;
const appliedBatchOpenState = readAppliedBatchOpenState();
const appliedBatchDetailState = new Map();
const annotationScrollPositions = new Map();
const historySummaryExpandedState = new Set();
const historyDiffOpenState = new Map();
let activeMainDiffState = null;

// Lucide linear SVG icons (14px–16px, stroke-based)
const LUCIDE_ICONS = {
  check: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>',
  circleDot: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/></svg>',
  chevronRight: '<svg class="ll-ann-record-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>',
  chevronDown: '<svg class="ll-ann-record-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
  diffChevron: '<svg class="ll-diff-file-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>',
  fileCode: '<svg class="ll-diff-file-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="m10 13-2 2 2 2"/><path d="m14 17 2-2-2-2"/></svg>',
  maximize: '<svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" x2="14" y1="3" y2="10"/><line x1="3" x2="10" y1="21" y2="14"/></svg>',
  locate: '<svg viewBox="0 0 24 24" aria-hidden="true"><line x1="2" x2="5" y1="12" y2="12"/><line x1="19" x2="22" y1="12" y2="12"/><line x1="12" x2="12" y1="2" y2="5"/><line x1="12" x2="12" y1="19" y2="22"/><circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.5"/></svg>',
  pencil: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/><path d="m15 5 4 4"/></svg>',
  rotateCcw: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/></svg>',
  ellipsis: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/></svg>',
  trash: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/></svg>',
  history: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/></svg>',
};

function closeAllAnnotationMenus() {
  annotationsList.querySelectorAll(".ll-ann-more-menu:not([hidden])").forEach((menu) => {
    menu.hidden = true;
    menu.classList.remove("open-up");
  });
  annotationsList.querySelectorAll('.ll-ann-more-btn[aria-expanded="true"]').forEach((btn) => {
    btn.setAttribute("aria-expanded", "false");
  });
}

document.addEventListener("click", (event) => {
  if (!event.target.closest(".ll-ann-more")) {
    closeAllAnnotationMenus();
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closeAllAnnotationMenus();
    if (mainDiffViewer && !mainDiffViewer.hidden) {
      closeMainDiffViewer();
    }
  }
});

const settingsModal = initSettingsModal({
  onSaved: (cfg) => populateModelSelect(cfg),
});

if (!projectId) {
  window.location.href = "./index.html";
}

// === Navigation & Tabs ===
function switchRightTab(tabName) {
  document.querySelectorAll(".reader-tab").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  const map = {
    annotations: "tabPanelAnnotations",
    source: "tabPanelSource",
    compile: "tabPanelCompile",
    history: "tabPanelHistory",
  };
  Object.entries(map).forEach(([k, id]) => {
    document.getElementById(id).classList.toggle("active", k === tabName);
  });
  if (tabName === "source") {
    requestAnimationFrame(() => updateSourceGutter());
  }
}

document.querySelectorAll(".reader-tab").forEach((btn) => {
  btn.addEventListener("click", () => switchRightTab(btn.dataset.tab));
});

// Resizable split pane
let resizing = false;
paneResizer.addEventListener("mousedown", (e) => {
  resizing = true;
  e.preventDefault();
});
window.addEventListener("mousemove", (e) => {
  if (!resizing) return;
  const totalW = window.innerWidth;
  const desired = Math.max(320, Math.min(totalW - 420, totalW - e.clientX - 44));
  document.body.style.setProperty("--summary-pane-width", `${desired}px`);
});
window.addEventListener("mouseup", () => {
  resizing = false;
});

// === Load Settings for Model Picker ===
function populateModelSelect(cfg) {
  const profiles = cfg?.ai?.profiles || [];
  const activeId = cfg?.ai?.activeProfileId || "";
  composerModelSelect.innerHTML = profiles
    .map((p) => `<option value="${escapeHtml(p.id)}" ${p.id === activeId ? "selected" : ""}>${escapeHtml(p.name || p.model || "默认配置")}</option>`)
    .join("");
  if (cfg?.latex && typeof cfg.latex.autoCompileAfterAi === "boolean") {
    autoCompileToggle.checked = cfg.latex.autoCompileAfterAi;
  }
}

async function loadSettingsMeta() {
  try {
    const cfg = await apiFetch("/api/settings");
    populateModelSelect(cfg);
  } catch {
    // ignore
  }
}

// === Load Project & Hydrate UI ===
async function loadProject({ reloadPdf = true, keepScroll = false } = {}) {
  try {
    project = await apiFetch(`/api/project?id=${encodeURIComponent(projectId)}`);
    document.title = `${project.title} - MarkToTeX`;
    projectTitleEl.textContent = project.title;
    projectTitleEl.title = project.title;
    downloadPdfBtn.href = `/api/project/pdf?id=${encodeURIComponent(projectId)}`;

    renderFileSelectors();
    renderCompileTab();
    renderAnnotationsPanel();
    renderHistoryTab();

    // Load initial source file
    const editableFiles = (project.files || []).filter((f) => f.editable);
    if (!currentSourcePath || !editableFiles.some((f) => f.path === currentSourcePath)) {
      currentSourcePath = project.mainTex || editableFiles[0]?.path || "";
    }
    if (currentSourcePath) {
      await openSourceFile(currentSourcePath, { switchTab: false });
    }

    if (reloadPdf) {
      if (project.hasPdf) {
        emptyPdfState.hidden = true;
        await loadAndRenderPdf({ keepScroll });
      } else {
        pdfViewer.innerHTML = "";
        emptyPdfState.hidden = false;
      }
    }
  } catch (err) {
    showToast(err.message, { error: true });
  }
}

function renderFileSelectors() {
  const files = project.files || [];
  const editable = files.filter((f) => f.editable);
  sourceFileSelect.innerHTML = editable
    .map((f) => `<option value="${escapeHtml(f.path)}">${escapeHtml(f.path)}</option>`)
    .join("");
  if (currentSourcePath) sourceFileSelect.value = currentSourcePath;

  const texFiles = files.filter((f) => f.path.endsWith(".tex"));
  compileMainTexSelect.innerHTML = texFiles
    .map((f) => `<option value="${escapeHtml(f.path)}" ${f.path === project.mainTex ? "selected" : ""}>${escapeHtml(f.path)}</option>`)
    .join("");
  compileEngineSelect.value = project.compiler || "auto";
}

// === PDF.js Rendering & Text Selection ===
async function loadAndRenderPdf({ keepScroll = false } = {}) {
  const prevScrollTop = keepScroll ? pdfViewer.scrollTop : 0;
  try {
    const resp = await fetch(`/api/project/pdf?id=${encodeURIComponent(projectId)}&t=${Date.now()}`, { cache: "no-store" });
    if (!resp.ok) throw new Error("无法加载 PDF");
    const buffer = await resp.arrayBuffer();
    pdfDoc = await pdfjsLib.getDocument({ data: buffer }).promise;
    pageTotalLabel.textContent = String(pdfDoc.numPages);
    await renderAllPdfPages();
    if (keepScroll) {
      pdfViewer.scrollTop = prevScrollTop;
    }
    updateCurrentVisiblePage();
  } catch (err) {
    console.error(err);
    emptyPdfState.hidden = false;
  }
}

async function renderAllPdfPages(options = {}) {
  if (!pdfDoc) return;
  const seq = ++pdfRenderSeq;
  const targetZoom = pdfZoom;
  const { keepAnchor = null } = options;

  const host = document.createElement("div");
  host.className = "pdf-pages";

  const availW = Math.max(pdfViewer.clientWidth - 40, 360);
  const dpr = window.devicePixelRatio || 1;

  for (let p = 1; p <= pdfDoc.numPages; p += 1) {
    if (seq !== pdfRenderSeq) return;
    const page = await pdfDoc.getPage(p);
    if (seq !== pdfRenderSeq) return;
    const baseVp = page.getViewport({ scale: 1 });
    const scale = Math.min(availW / baseVp.width, 1.55) * targetZoom;
    const viewport = page.getViewport({ scale });

    const pageEl = document.createElement("article");
    pageEl.className = "pdf-page";
    pageEl.dataset.pageNumber = String(p);
    pageEl.style.width = `${viewport.width}px`;
    pageEl.style.height = `${viewport.height}px`;

    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(viewport.width * dpr);
    canvas.height = Math.floor(viewport.height * dpr);
    canvas.style.width = `${viewport.width}px`;
    canvas.style.height = `${viewport.height}px`;

    const ctx = canvas.getContext("2d");
    const transform = dpr === 1 ? null : [dpr, 0, 0, dpr, 0, 0];
    await page.render({ canvasContext: ctx, viewport, transform }).promise;
    if (seq !== pdfRenderSeq) return;

    const textLayer = document.createElement("div");
    textLayer.className = "pdf-text-layer";
    textLayer.style.setProperty("--scale-factor", `${scale}`);

    const boxLayer = document.createElement("div");
    boxLayer.className = "pdf-box-layer";
    boxLayer.dataset.pageNumber = String(p);

    pageEl.append(canvas, textLayer, boxLayer);
    host.appendChild(pageEl);

    const textContent = await page.getTextContent();
    if (seq !== pdfRenderSeq) return;
    await new pdfjsLib.TextLayer({
      textContentSource: textContent,
      container: textLayer,
      viewport,
    }).render();
  }

  if (seq !== pdfRenderSeq) return;
  pdfViewer.replaceChildren(host);
  renderedPdfZoom = targetZoom;
  pdfZoomLabel.textContent = `${Math.round(pdfZoom * 100)}%`;
  renderAnnotationBoxesOnPdf();
  if (keepAnchor) {
    restorePdfZoomAnchor(keepAnchor);
  }
  updateCurrentVisiblePage();
}

function renderAnnotationBoxesOnPdf() {
  const annotations = project?.annotations || [];
  document.querySelectorAll(".pdf-box-layer").forEach((layer) => {
    const pageNum = Number(layer.dataset.pageNumber);
    layer.querySelectorAll(".pdf-ann-box").forEach((el) => el.remove());

    annotations.forEach((ann, idx) => {
      if (Number(ann.page) !== pageNum) return;
      if (ann.status === "applied" && annFilter === "pending") return;
      appendAnnotationBox(layer, ann, { number: idx + 1 });
    });

    if (pendingDraftBox && !pendingDraftBox.editId && Number(pendingDraftBox.page) === pageNum) {
      appendAnnotationBox(layer, pendingDraftBox, { draft: true });
    }
  });
}

function normalizedHighlightRects(annotation) {
  const rects = Array.isArray(annotation?.highlightRects)
    ? annotation.highlightRects
    : annotation?.rect?.highlightRects;
  if (!Array.isArray(rects)) return [];
  return rects.filter((rect) =>
    rect && [rect.x, rect.y, rect.w, rect.h].every((value) => Number.isFinite(Number(value))) &&
    Number(rect.w) > 0 && Number(rect.h) > 0
  );
}

function appendAnnotationBox(layer, annotation, { number = 0, draft = false } = {}) {
  const r = annotation.rect || { x: 0.1, y: 0.1, w: 0.3, h: 0.08 };
  const boxWidth = Math.max(Number(r.w) || 0, 0.0001);
  const boxHeight = Math.max(Number(r.h) || 0, 0.0001);
  const highlightRects = normalizedHighlightRects(annotation);
  const box = document.createElement("div");
  box.className = [
    "pdf-ann-box",
    highlightRects.length ? "has-text-highlights" : "",
    draft ? "is-draft" : "",
    annotation.status === "applied" ? "is-applied" : "",
    annotation.id === activeAnnotationId ? "is-active" : "",
  ].filter(Boolean).join(" ");
  if (!draft) box.dataset.annId = annotation.id;
  box.dataset.color = annotation.color || "blue";
  box.style.left = `${Number(r.x) * 100}%`;
  box.style.top = `${Number(r.y) * 100}%`;
  box.style.width = `${boxWidth * 100}%`;
  box.style.height = `${boxHeight * 100}%`;
  box.title = draft ? "所选文字" : `#${number} ${annotation.comment || ""}`;

  highlightRects.forEach((highlightRect) => {
    const highlight = document.createElement("span");
    highlight.className = "pdf-ann-highlight";
    highlight.style.left = `${((Number(highlightRect.x) - Number(r.x)) / boxWidth) * 100}%`;
    highlight.style.top = `${((Number(highlightRect.y) - Number(r.y)) / boxHeight) * 100}%`;
    highlight.style.width = `${(Number(highlightRect.w) / boxWidth) * 100}%`;
    highlight.style.height = `${(Number(highlightRect.h) / boxHeight) * 100}%`;
    box.appendChild(highlight);
  });

  if (!draft) {
    const badge = document.createElement("span");
    badge.className = "pdf-ann-badge";
    badge.textContent = `#${number}`;
    box.appendChild(badge);

    box.addEventListener("click", (event) => {
      event.stopPropagation();
      selectAnnotation(annotation.id, { scrollCard: true });
    });
    box.addEventListener("dblclick", (event) => {
      event.stopPropagation();
      openEditBoxPopover(annotation, event.clientX, event.clientY);
    });
  }
  layer.appendChild(box);
}

// === Floating Popover for New / Edit Box Annotation ===
function positionPopover(clientX, clientY) {
  const frame = boxCommentPopover.closest(".paper-frame");
  const frameRect = frame.getBoundingClientRect();
  const pw = boxCommentPopover.offsetWidth || 390;
  const ph = boxCommentPopover.offsetHeight || 410;
  const left = Math.max(12, Math.min(clientX - frameRect.left + 10, frameRect.width - pw - 12));
  const top = Math.max(12, Math.min(clientY - frameRect.top + 10, frameRect.height - ph - 12));
  boxCommentPopover.style.left = `${left}px`;
  boxCommentPopover.style.top = `${top}px`;
}

function setPopoverColor(color) {
  if (pendingDraftBox) pendingDraftBox.color = color;
  boxCommentPopover.querySelectorAll(".color-swatch").forEach((dot) => {
    dot.classList.toggle("active", dot.dataset.color === color);
  });
  if (pendingDraftBox && !pendingDraftBox.editId) renderAnnotationBoxesOnPdf();
}

boxCommentPopover.querySelectorAll(".color-swatch").forEach((dot) => {
  dot.addEventListener("click", () => setPopoverColor(dot.dataset.color));
});

async function openNewBoxPopover(pageNumber, rect, clientX, clientY, prefilledText = "", highlightRects = []) {
  pendingDraftBox = {
    page: pageNumber,
    // Keep a nested copy for compatibility with a server process that was
    // already running before highlightRects became a first-class field.
    rect: { ...rect, highlightRects },
    highlightRects,
    extractedText: prefilledText,
    thumbnailBase64: "",
    sourceFile: "",
    sourceLineStart: 0,
    sourceLineEnd: 0,
    sourceConfidence: "",
    color: "yellow",
  };
  const draft = pendingDraftBox;
  popoverTitle.textContent = "批注";
  popoverPageLabel.textContent = `第 ${pageNumber} 页 · 新建`;
  popoverSourceBadge.textContent = "SyncTeX 定位中…";
  popoverExcerpt.textContent = prefilledText || "正在提取所选文字…";
  popoverCommentInput.value = "";
  popoverDeleteBtn.hidden = true;
  setPopoverColor("yellow");
  boxCommentPopover.hidden = false;
  positionPopover(clientX, clientY);
  popoverCommentInput.focus();

  try {
    const located = await apiFetch("/api/project/locate-box", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: projectId, page: pageNumber, rect, includeThumbnail: true }),
    });
    if (pendingDraftBox !== draft) return;
    draft.extractedText = prefilledText || located.extractedText || "";
    draft.thumbnailBase64 = located.thumbnailBase64 || "";
    draft.sourceFile = located.sourceFile || "";
    draft.sourceLineStart = located.sourceLineStart || 0;
    draft.sourceLineEnd = located.sourceLineEnd || 0;
    draft.sourceConfidence = located.sourceConfidence || "";

    popoverExcerpt.textContent = draft.extractedText || "（暂无文字预览）";
    popoverSourceBadge.textContent = draft.sourceFile
      ? `${draft.sourceFile}${draft.sourceLineStart ? `:L${draft.sourceLineStart}-${draft.sourceLineEnd || draft.sourceLineStart}` : ""}`
      : "未精确定位行号";
  } catch {
    if (pendingDraftBox !== draft) return;
    popoverSourceBadge.textContent = "待匹配源码";
  }
}

function openEditBoxPopover(ann, clientX, clientY) {
  pendingDraftBox = { ...ann, editId: ann.id };
  popoverTitle.textContent = "批注";
  popoverPageLabel.textContent = `第 ${ann.page} 页 · 编辑`;
  popoverSourceBadge.textContent = ann.sourceFile
    ? `${ann.sourceFile}${ann.sourceLineStart ? `:L${ann.sourceLineStart}` : ""}`
    : "未定位行号";
  popoverExcerpt.textContent = ann.extractedText || "（暂无文字预览）";
  popoverCommentInput.value = ann.comment || "";
  setPopoverColor(ann.color || "blue");
  popoverDeleteBtn.hidden = false;
  boxCommentPopover.hidden = false;
  positionPopover(clientX, clientY);
  popoverCommentInput.focus();
}

function hideBoxPopover() {
  const hadDraftHighlight = pendingDraftBox && !pendingDraftBox.editId;
  boxCommentPopover.hidden = true;
  pendingDraftBox = null;
  if (hadDraftHighlight) renderAnnotationBoxesOnPdf();
}

async function saveBoxPopover() {
  if (!pendingDraftBox) return;
  const comment = popoverCommentInput.value.trim();
  if (!comment) {
    showToast("请填写修改意见", { error: true });
    popoverCommentInput.focus();
    return;
  }
  popoverSaveBtn.disabled = true;
  try {
    if (pendingDraftBox.editId) {
      const res = await apiFetch("/api/project/annotations/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id: projectId,
          annotationId: pendingDraftBox.editId,
          updates: { comment, color: pendingDraftBox.color },
        }),
      });
      project.annotations = res.annotations;
      activeAnnotationId = pendingDraftBox.editId;
      showToast("批注已更新");
    } else {
      const res = await apiFetch("/api/project/annotations/add", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id: projectId,
          annotation: { ...pendingDraftBox, comment },
        }),
      });
      project.annotations = res.annotations;
      activeAnnotationId = res.annotation.id;
      showToast("已保存批注");
    }
    hideBoxPopover();
    renderAnnotationBoxesOnPdf();
    renderAnnotationsPanel();
    switchRightTab("annotations");
  } catch (err) {
    showToast(err.message, { error: true });
  } finally {
    popoverSaveBtn.disabled = false;
  }
}

popoverCancelBtn.addEventListener("click", hideBoxPopover);
popoverCloseBtn.addEventListener("click", hideBoxPopover);
popoverSaveBtn.addEventListener("click", saveBoxPopover);
popoverDeleteBtn.addEventListener("click", async () => {
  const annotationId = pendingDraftBox?.editId;
  if (!annotationId) return;
  popoverDeleteBtn.disabled = true;
  try {
    const res = await apiFetch("/api/project/annotations/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: projectId, annotationId }),
    });
    project.annotations = res.annotations;
    if (activeAnnotationId === annotationId) activeAnnotationId = "";
    hideBoxPopover();
    renderAnnotationBoxesOnPdf();
    renderAnnotationsPanel();
    showToast("批注已删除");
  } catch (err) {
    showToast(err.message, { error: true });
  } finally {
    popoverDeleteBtn.disabled = false;
  }
});

const popoverHeader = boxCommentPopover.querySelector(".translation-window-header");
popoverHeader.addEventListener("pointerdown", (event) => {
  if (event.target.closest("button")) return;
  event.preventDefault();
  const rect = boxCommentPopover.getBoundingClientRect();
  popoverDragState = {
    pointerId: event.pointerId,
    offsetX: event.clientX - rect.left,
    offsetY: event.clientY - rect.top,
  };
  popoverHeader.setPointerCapture(event.pointerId);
});
popoverHeader.addEventListener("pointermove", (event) => {
  if (!popoverDragState || popoverDragState.pointerId !== event.pointerId) return;
  const frameRect = boxCommentPopover.closest(".paper-frame").getBoundingClientRect();
  const maxLeft = Math.max(8, frameRect.width - boxCommentPopover.offsetWidth - 8);
  const maxTop = Math.max(8, frameRect.height - boxCommentPopover.offsetHeight - 8);
  const left = Math.max(8, Math.min(maxLeft, event.clientX - frameRect.left - popoverDragState.offsetX));
  const top = Math.max(8, Math.min(maxTop, event.clientY - frameRect.top - popoverDragState.offsetY));
  boxCommentPopover.style.left = `${left}px`;
  boxCommentPopover.style.top = `${top}px`;
});
function finishPopoverDrag(event) {
  if (!popoverDragState) return;
  popoverHeader.releasePointerCapture?.(popoverDragState.pointerId);
  popoverDragState = null;
}
popoverHeader.addEventListener("pointerup", finishPopoverDrag);
popoverHeader.addEventListener("pointercancel", finishPopoverDrag);
popoverCommentInput.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    e.preventDefault();
    saveBoxPopover();
  } else if (e.key === "Escape") {
    hideBoxPopover();
  }
});

// === Text Selection ===
function getSelectionHighlightRects(range, pageBounds) {
  const pixelRects = Array.from(range.getClientRects())
    .map((rect) => ({
      left: Math.max(pageBounds.left, rect.left),
      top: Math.max(pageBounds.top, rect.top),
      right: Math.min(pageBounds.right, rect.right),
      bottom: Math.min(pageBounds.bottom, rect.bottom),
    }))
    .filter((rect) => rect.right - rect.left > 0.5 && rect.bottom - rect.top > 0.5)
    .sort((a, b) => a.top - b.top || a.left - b.left);

  const mergedRects = [];
  pixelRects.forEach((rect) => {
    const previous = mergedRects.at(-1);
    const height = rect.bottom - rect.top;
    const previousHeight = previous ? previous.bottom - previous.top : 0;
    const verticalOverlap = previous
      ? Math.max(0, Math.min(previous.bottom, rect.bottom) - Math.max(previous.top, rect.top))
      : 0;
    const sameLine = previous && verticalOverlap >= Math.min(height, previousHeight) * 0.55;
    const closeEnough = previous && rect.left - previous.right <= Math.max(4, height * 0.45);
    if (sameLine && closeEnough) {
      previous.left = Math.min(previous.left, rect.left);
      previous.top = Math.min(previous.top, rect.top);
      previous.right = Math.max(previous.right, rect.right);
      previous.bottom = Math.max(previous.bottom, rect.bottom);
      return;
    }
    mergedRects.push({ ...rect });
  });

  return mergedRects.map((rect) => ({
    x: +((rect.left - pageBounds.left) / pageBounds.width).toFixed(4),
    y: +((rect.top - pageBounds.top) / pageBounds.height).toFixed(4),
    w: +((rect.right - rect.left) / pageBounds.width).toFixed(4),
    h: +((rect.bottom - rect.top) / pageBounds.height).toFixed(4),
  }));
}

pdfViewer.addEventListener("mouseup", () => {
  const sel = window.getSelection();
  const text = sel ? sel.toString().trim() : "";
  if (!text || !sel.rangeCount) {
    selectionMenu.hidden = true;
    return;
  }
  const range = sel.getRangeAt(0);
  const pageEl = range.startContainer.parentElement?.closest(".pdf-page");
  if (!pageEl) {
    selectionMenu.hidden = true;
    return;
  }
  const pageBounds = pageEl.getBoundingClientRect();
  const selBounds = range.getBoundingClientRect();
  const highlightRects = getSelectionHighlightRects(range, pageBounds);
  const rectBounds = highlightRects.length
    ? {
        left: Math.min(...highlightRects.map((rect) => rect.x)),
        top: Math.min(...highlightRects.map((rect) => rect.y)),
        right: Math.max(...highlightRects.map((rect) => rect.x + rect.w)),
        bottom: Math.max(...highlightRects.map((rect) => rect.y + rect.h)),
      }
    : null;
  pendingTextSelection = {
    page: Number(pageEl.dataset.pageNumber) || 1,
    text,
    rect: rectBounds ? {
      x: +rectBounds.left.toFixed(4),
      y: +rectBounds.top.toFixed(4),
      w: +Math.max(0.0001, rectBounds.right - rectBounds.left).toFixed(4),
      h: +Math.max(0.0001, rectBounds.bottom - rectBounds.top).toFixed(4),
    } : {
      x: +Math.max(0, (selBounds.left - pageBounds.left) / pageBounds.width).toFixed(4),
      y: +Math.max(0, (selBounds.top - pageBounds.top) / pageBounds.height).toFixed(4),
      w: +Math.min(1, Math.max(0.05, selBounds.width / pageBounds.width)).toFixed(4),
      h: +Math.min(1, Math.max(0.025, selBounds.height / pageBounds.height)).toFixed(4),
    },
    highlightRects,
    clientX: selBounds.left,
    clientY: selBounds.bottom,
  };
  selectionMenu.style.position = "fixed";
  selectionMenu.style.left = `${Math.max(12, Math.min(window.innerWidth - 220, selBounds.left))}px`;
  selectionMenu.style.top = `${Math.max(58, selBounds.top - 42)}px`;
  selectionMenu.hidden = false;
});

selectionAnnotateBtn.addEventListener("click", async () => {
  if (!pendingTextSelection) return;
  const sel = pendingTextSelection;
  selectionMenu.hidden = true;
  window.getSelection()?.removeAllRanges();
  await openNewBoxPopover(sel.page, sel.rect, sel.clientX, sel.clientY, sel.text, sel.highlightRects);
});

selectionLocateBtn.addEventListener("click", async () => {
  if (!pendingTextSelection) return;
  const sel = pendingTextSelection;
  selectionMenu.hidden = true;
  try {
    const loc = await apiFetch("/api/project/locate-box", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: projectId, page: sel.page, rect: sel.rect, includeThumbnail: false }),
    });
    if (loc.sourceFile) {
      await openSourceFile(loc.sourceFile, { switchTab: true, lineStart: loc.sourceLineStart, lineEnd: loc.sourceLineEnd });
      showToast(`已定位到 ${loc.sourceFile}:${loc.sourceLineStart || 1}`);
    } else {
      showToast("未能精确匹配源码行", { error: true });
    }
  } catch (err) {
    showToast(err.message, { error: true });
  }
});

// === Annotations Panel & AI Aggregation ===
function selectAnnotation(annId, { scrollPdf = false, scrollCard = false } = {}) {
  activeAnnotationId = annId;
  renderAnnotationBoxesOnPdf();
  renderAnnotationsPanel();
  if (scrollPdf) {
    const boxEl = pdfViewer.querySelector(`.pdf-ann-box[data-ann-id="${CSS.escape(annId)}"]`);
    if (boxEl) {
      boxEl.scrollIntoView({ behavior: "smooth", block: "center" });
    } else {
      const targetAnn = (project?.annotations || []).find((a) => a.id === annId);
      const pageEl = targetAnn
        ? pdfViewer.querySelector(`.pdf-page[data-page-number="${Number(targetAnn.page) || 1}"]`)
        : null;
      pageEl?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }
  if (scrollCard) {
    switchRightTab("annotations");
    const cardEl = annotationsList.querySelector(`.ll-ann-card[data-ann-id="${CSS.escape(annId)}"]`);
    const batch = cardEl?.closest("[data-batch-id]");
    if (batch && !isBatchExpanded(batch)) {
      setBatchExpanded(batch, true);
      persistAppliedBatchOpenState();
      updateBatchActions();
    }
    cardEl?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
}

function setAnnFilter(nextFilter) {
  if (annFilter !== nextFilter) annotationScrollPositions.set(annFilter, annotationsScroll.scrollTop);
  const scrollTop = annFilter === nextFilter ? annotationsScroll.scrollTop : annotationScrollPositions.get(nextFilter) || 0;
  annFilter = nextFilter;
  document.querySelectorAll("[data-ann-filter]").forEach((b) => {
    const isCurrent = b.dataset.annFilter === annFilter;
    b.classList.toggle("active", isCurrent);
    b.setAttribute("aria-selected", String(isCurrent));
  });
  renderAnnotationsPanel();
  annotationsScroll.scrollTop = scrollTop;
  renderAnnotationBoxesOnPdf();
}

document.querySelectorAll("[data-ann-filter]").forEach((btn) => {
  btn.addEventListener("click", () => setAnnFilter(btn.dataset.annFilter));
});

function renderDiffPreview() {
  if (!pendingDiffPreview || annFilter !== "pending") {
    diffPreviewHost.hidden = true;
    diffPreviewHost.innerHTML = "";
    return;
  }
  const d = pendingDiffPreview;
  const diffs = d.diffs || [];
  diffPreviewHost.hidden = false;
  diffPreviewHost.innerHTML = `
    <div class="ll-diff-card">
      <div class="ll-diff-header">
        <div class="ll-diff-header-row">
          <strong class="ll-diff-title">修改预览（尚未写入文件）</strong>
          <span class="ll-diff-badge">${diffs.length} 个文件变更</span>
        </div>
        <div class="ll-diff-summary">${escapeHtml(d.summary)}</div>
      </div>
      <div class="ll-diff-preview-files">
        ${diffs
          .map(
            (f, idx) => `
            <details class="ll-diff-file" open>
              <summary class="ll-diff-file-summary">
                <span class="ll-diff-file-left">
                  ${LUCIDE_ICONS.diffChevron}
                  ${LUCIDE_ICONS.fileCode}
                  <span class="ll-diff-file-name" title="${escapeHtml(f.file)}">${escapeHtml(f.file)}</span>
                </span>
                <span class="ll-diff-file-right">
                  <span class="ll-diff-stat-add">+${f.addedLines}</span>
                  <span class="ll-diff-stat-del">-${f.removedLines}</span>
                  <button class="ll-diff-file-open-btn" type="button" data-preview-full-diff="${idx}" title="在主区域查看完整 Diff" aria-label="在主区域查看完整 Diff">${LUCIDE_ICONS.maximize}</button>
                </span>
              </summary>
              ${renderGitHubDiffTableHtml(f.unifiedDiff)}
            </details>
          `
          )
          .join("")}
      </div>
      <div class="ll-diff-actions">
        <button id="discardPreviewBtn" class="ll-btn sm" type="button">取消</button>
        <button id="confirmApplyPreviewBtn" class="ll-btn sm primary" type="button">确认应用</button>
      </div>
    </div>
  `;
  diffPreviewHost.querySelectorAll("[data-preview-full-diff]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      openMainDiffViewer({
        title: "修改预览（尚未写入文件）",
        meta: `${diffs.length} 个文件变更`,
        summary: d.summary || "",
        diffs,
        activeFileIndex: Number(btn.dataset.previewFullDiff) || 0,
      });
    });
  });
  document.getElementById("discardPreviewBtn")?.addEventListener("click", () => {
    pendingDiffPreview = null;
    aiThinkingState = null;
    renderAnnotationsPanel();
  });
  document.getElementById("confirmApplyPreviewBtn")?.addEventListener("click", applyPreviewedEdits);
}

function updateSendToAiButton() {
  const all = project?.annotations || [];
  const pendingAll = all.filter((a) => a.status !== "applied");
  const hasGlobal = Boolean(globalInstructionInput?.value.trim());
  sendToAiBtnText.textContent = isAiRunning
    ? "正在执行修改…"
    : pendingAll.length > 0
      ? `应用修改 (${pendingAll.length})`
      : hasGlobal
        ? "按全局要求修改"
        : "应用修改";
  sendToAiBtn.disabled = isAiRunning || (pendingAll.length === 0 && !hasGlobal);
}

function executionStatusIconHtml(status, label = "") {
  const statusClass = ["running", "success", "error", "idle"].includes(status) ? status : "idle";
  return `<span class="ll-execution-status-icon is-${statusClass}" role="img" aria-label="${escapeHtml(label || statusClass)}"></span>`;
}

const executionStatuses = {
  running: { label: "执行中", icon: "running" },
  done: { label: "已完成", icon: "success" },
  cancelled: { label: "已停止", icon: "idle" },
  error: { label: "失败", icon: "error" },
  rolledBack: { label: "已回退", icon: "idle" },
};

function executionEntryView(entry, { taskStatus = "done", isLast = false } = {}) {
  const round = Number(entry.round) || 0;
  const meta = [];
  let title = "执行步骤";
  let detailHtml = "";
  let status = "idle";
  let statusLabel = "已记录";

  if (round > 0) meta.push(`R${round}`);

  if (entry.kind === "progress") {
    title = entry.phase || "进度更新";
    if (entry.completed) detailHtml += `<p>${escapeHtml(entry.completed)}</p>`;
    if (entry.next) detailHtml += `<p class="ll-execution-next"><span>下一步</span>${escapeHtml(entry.next)}</p>`;
    if (taskStatus === "running" && isLast) {
      status = "running";
      statusLabel = "执行中";
    }
  } else if (entry.kind === "thought") {
    title = "模型分析记录";
    detailHtml = entry.text ? `<p>${escapeHtml(entry.text)}</p>` : "";
    if (taskStatus === "running" && isLast) {
      status = "running";
      statusLabel = "执行中";
    }
  } else if (entry.kind === "reasoning") {
    title = "模型推理日志";
    detailHtml = entry.text
      ? `<pre class="ll-thinking-reasoning-pre" data-reasoning-entry="${entry.id}">${escapeHtml(entry.text)}</pre>`
      : "";
    if (taskStatus === "running" && isLast) {
      status = "running";
      statusLabel = "执行中";
    }
  } else if (entry.kind === "edit") {
    title = "暂存源码修改";
    status = "success";
    statusLabel = "已暂存";
    if (entry.file) meta.push(entry.file);
    meta.push(`+${Number(entry.addedLines) || 0} −${Number(entry.removedLines) || 0}`);
    detailHtml = entry.reason ? `<p>${escapeHtml(entry.reason)}</p>` : "";
  } else {
    title = entry.label || entry.tool || "工具调用";
    if (entry.tool) meta.push(entry.tool);
    if (entry.running) {
      status = "running";
      statusLabel = "执行中";
    } else if (entry.ok === false) {
      status = "error";
      statusLabel = "失败";
    } else {
      status = "success";
      statusLabel = "成功";
    }
    detailHtml = entry.summary ? `<p>${escapeHtml(entry.summary)}</p>` : "";
  }

  const hasDetails = Boolean(detailHtml);
  const nodeBody = `
    <span class="ll-execution-node-main">
      <span class="ll-execution-node-title">${escapeHtml(title)}</span>
      ${meta.length ? `<span class="ll-execution-node-meta">${meta.map(escapeHtml).join(" · ")}</span>` : ""}
    </span>
    <span class="ll-execution-node-state is-${status}">${escapeHtml(statusLabel)}</span>
  `;

  return `
    <li class="ll-thinking-step ll-execution-node is-${status}" data-entry-id="${entry.id}">
      <span class="ll-execution-node-rail">${executionStatusIconHtml(status, statusLabel)}</span>
      ${
        hasDetails
          ? `<details class="ll-execution-node-details" data-batch-detail="node:${escapeHtml(entry.id)}"${status === "error" ? " open" : ""}>
              <summary>${nodeBody}</summary>
              <div class="ll-execution-node-detail">${detailHtml}</div>
            </details>`
          : `<div class="ll-execution-node-details is-static">${nodeBody}</div>`
      }
    </li>
  `;
}

function renderAiThinkingStepHtml(entry, options = {}) {
  if (!entry || entry.kind === "report") return "";
  return executionEntryView(entry, options);
}

function getValidationSteps(steps) {
  return (steps || []).filter(
    (step) => step?.kind === "tool" && ["validate_edits", "finish"].includes(String(step.tool || ""))
  );
}

function renderChangeSummaryHtml({ revision = null, entries = [], touchedFiles = [], items = [], diffs = [], summary = "" } = {}) {
  const reportStep = [...entries].reverse().find((entry) => entry?.kind === "report");
  const rawSummary = String(summary || reportStep?.summary || revision?.summary || "").trim();
  const annotationResponses = Array.isArray(revision?.annotationResponses) ? revision.annotationResponses : [];
  const itemById = new Map(items.map((item) => [String(item?.ann?.id || ""), item]));
  const stagedEdits = entries.filter((entry) => entry?.kind === "edit");
  const actualDiffs = Array.isArray(diffs) ? diffs.filter((diff) => diff?.file && diff?.unifiedDiff) : [];
  const impactFiles = actualDiffs.length
    ? actualDiffs.map((diff) => diff.file)
    : [...new Set((touchedFiles || []).filter(Boolean))];
  const validationSteps = getValidationSteps(entries);
  const hasChangeData = annotationResponses.length || stagedEdits.length || rawSummary || impactFiles.length || validationSteps.length;
  if (!hasChangeData) return "";

  const compactChangeText = (value, limit = 96) => {
    const full = String(value || "").replace(/\s+/g, " ").trim();
    if (full.length <= limit) return { full, compact: full, truncated: false };
    return { full, compact: `${full.slice(0, limit).trimEnd()}…`, truncated: true };
  };

  const changeItems = annotationResponses.length
    ? annotationResponses.map((response) => {
        const annotationId = String(response.annotation_id || "");
        const item = itemById.get(annotationId);
        const number = item?.number;
        const ann = item?.ann;
        const explanation = compactChangeText(response.explanation || response.status || "已处理");
        const location = ann?.sourceFile
          ? `${ann.sourceFile}${ann.sourceLineStart ? `:L${ann.sourceLineStart}${ann.sourceLineEnd && ann.sourceLineEnd !== ann.sourceLineStart ? `-${ann.sourceLineEnd}` : ""}` : ""}`
          : "";
        return `
          <li class="ll-change-item">
            <div class="ll-change-item-meta">
              ${number ? `<button class="ll-change-ann-link" type="button" data-summary-ann-id="${escapeHtml(annotationId)}">批注 #${number}</button>` : ""}
              ${
                location
                  ? `<button class="ll-change-location" type="button" data-batch-open-file="${escapeHtml(ann.sourceFile)}" data-line-start="${Number(ann.sourceLineStart) || 1}" data-line-end="${Number(ann.sourceLineEnd) || Number(ann.sourceLineStart) || 1}">${escapeHtml(location)}</button>`
                  : ""
              }
            </div>
            <p class="ll-change-item-text">${escapeHtml(explanation.compact)}</p>
            ${
              explanation.truncated
                ? `<details class="ll-change-item-detail" data-batch-detail="annotation:${escapeHtml(annotationId)}"><summary>查看完整说明</summary><p>${escapeHtml(explanation.full)}</p></details>`
                : ""
            }
          </li>
        `;
      }).join("")
    : stagedEdits.map((entry) => {
        const reason = compactChangeText(entry.reason || "已暂存源码修改");
        return `
          <li class="ll-change-item">
            <div class="ll-change-item-meta">
              <span class="ll-change-item-label">源码修改</span>
              ${entry.file ? `<button class="ll-change-location" type="button" data-batch-open-file="${escapeHtml(entry.file)}">${escapeHtml(entry.file)}</button>` : ""}
            </div>
            <p class="ll-change-item-text">${escapeHtml(reason.compact)}</p>
            ${reason.truncated ? `<details class="ll-change-item-detail" data-batch-detail="edit:${escapeHtml(entry.id)}"><summary>查看完整说明</summary><p>${escapeHtml(reason.full)}</p></details>` : ""}
          </li>
        `;
      }).join("");

  const impactHtml = actualDiffs.length
    ? actualDiffs.map((diff) => `
        <details class="ll-change-diff" data-batch-detail="diff:${escapeHtml(diff.file)}">
          <summary>
            <span class="ll-change-diff-file">${escapeHtml(diff.file)}</span>
            <span class="ll-change-diff-stats"><span class="ll-diff-stat-add">+${Number(diff.addedLines) || 0}</span><span class="ll-diff-stat-del">−${Number(diff.removedLines) || 0}</span></span>
          </summary>
          <div class="ll-change-diff-body">${renderGitHubDiffTableHtml(diff.unifiedDiff)}</div>
        </details>
      `).join("")
    : impactFiles.map((file) => `<button class="ll-change-file" type="button" data-batch-open-file="${escapeHtml(file)}">${escapeHtml(file)}</button>`).join("");

  const validationHtml = validationSteps.length
    ? validationSteps.map((step) => {
        const state = step.running ? "running" : step.ok === false ? "error" : "success";
        const label = step.running ? "执行中" : step.ok === false ? "失败" : "成功";
        return `
          <div class="ll-change-validation is-${state}">
            ${executionStatusIconHtml(state, label)}
            <span class="ll-change-validation-main">
              <span>${escapeHtml(step.label || step.tool || "工具验证")}</span>
              ${step.summary ? `<span class="ll-change-validation-result">${escapeHtml(step.summary)}</span>` : ""}
            </span>
            ${step.tool ? `<code>${escapeHtml(step.tool)}</code>` : ""}
          </div>
        `;
      }).join("")
    : `<p class="ll-change-empty">未记录工具验证结果</p>`;

  return `
    <section class="ll-change-summary" aria-label="变更摘要">
      <h3 class="ll-change-summary-title">变更摘要</h3>
      <div class="ll-change-group">
        <h4>修改内容</h4>
        ${changeItems ? `<ul class="ll-change-list">${changeItems}</ul>` : `<p class="ll-change-empty">暂无结构化修改条目</p>`}
        ${
          rawSummary
            ? `<details class="ll-change-raw" data-batch-detail="summary">
                <summary>查看完整原始修改说明</summary>
                <p>${escapeHtml(rawSummary)}</p>
              </details>`
            : ""
        }
      </div>
      <div class="ll-change-group">
        <h4>影响范围</h4>
        ${impactHtml ? `<div class="ll-change-impact">${impactHtml}</div>` : `<p class="ll-change-empty">尚未产生文件变更记录</p>`}
      </div>
      <div class="ll-change-group">
        <h4>校验结果 <span>工具实际验证</span></h4>
        <div class="ll-change-validations">${validationHtml}</div>
      </div>
    </section>
  `;
}

function renderAiThinkingPanel({ scrollIntoView = false } = {}) {
  const st = aiThinkingState;
  const inApplied = annFilter === "applied";
  const showActiveBatch = inApplied && ["running", "error"].includes(st?.status);
  annotationsScroll.classList.toggle("has-thinking", !inApplied && Boolean(st));
  rememberBatchDetails(aiThinkingHost);
  aiThinkingHost.classList.toggle("is-applied-batch-host", showActiveBatch);
  if (!st || (inApplied && !showActiveBatch)) {
    aiThinkingHost.hidden = true;
    aiThinkingHost.innerHTML = "";
    updateBatchActions();
    return;
  }
  const statusView = executionStatuses[st.status];
  const completedBatches = buildAppliedSendBatches(project?.annotations || [], project?.revisions || [])
    .filter((batch) => !batch.isLegacy).length;
  const executionNumber = completedBatches + 1;
  const budgetText = `轮次 ${Number(st.round) || 0} · 工具 ${Number(st.toolCalls) || 0}`;
  const touchedFiles = Array.isArray(st.touchedFiles) ? st.touchedFiles : [];
  const entries = Array.isArray(st.entries) ? st.entries : [];
  const timelineEntries = entries.filter((entry) => entry?.kind !== "report");
  const shouldOpenLog = ["running", "error"].includes(st.status);
  const timeline = timelineEntries.map((entry, index) => renderAiThinkingStepHtml(entry, {
    taskStatus: st.status,
    isLast: index === timelineEntries.length - 1,
  })).join("");
  const summary = renderChangeSummaryHtml({ entries, touchedFiles, diffs: st.diffs || [], summary: st.summary || "" });
  const statusText = `<p class="ll-thinking-status" role="status" aria-live="polite">${escapeHtml(st.detail || "")}</p>`;
  const action = st.status === "running"
    ? '<button id="stopAiRevisionBtn" class="ll-thinking-ctrl-btn danger" type="button">停止</button>'
    : '<button id="dismissAiThinkingBtn" class="ll-thinking-ctrl-btn" type="button" title="关闭本次执行记录">关闭</button>';

  aiThinkingHost.hidden = false;
  const wasBatchHeaderFocused = aiThinkingHost.contains(document.activeElement)
    && document.activeElement.matches(".ll-send-batch-head");
  const scrollTop = annotationsScroll.scrollTop;
  aiThinkingHost.innerHTML = showActiveBatch
    ? renderBatchGroupHtml({
        batchId: st.batchId,
        title: `第 ${executionNumber} 次修改`,
        time: st.startedAt,
        status: statusView,
        metadata: `${st.annotationCount} 条批注 · ${touchedFiles.length} 个文件`,
        preview: st.summary || st.detail,
        body: `
          ${summary}
          <div class="ll-send-batch-runtime">${statusText}${action}</div>
          ${timeline ? renderBatchLogHtml(timeline, budgetText, shouldOpenLog) : ""}
        `,
        defaultOpen: true,
      })
    : `
    <details id="aiThinkingCard" class="ll-thinking-card is-${escapeHtml(st.status)}"${st.open ? " open" : ""}>
      <summary class="ll-thinking-header">
        <span class="ll-thinking-header-left">
          <svg class="ll-thinking-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>
          ${executionStatusIconHtml(statusView.icon, statusView.label)}
          <span class="ll-thinking-title">执行记录 #${executionNumber}</span>
          <span class="ll-execution-header-status is-${statusView.icon}">${statusView.label}</span>
        </span>
        <span class="ll-thinking-header-right">
          <span class="ll-thinking-budget">${escapeHtml(budgetText)}</span>
          ${action}
        </span>
      </summary>
      <div class="ll-thinking-body">
        ${summary}
        ${statusText}
        ${
          timelineEntries.length
            ? `<details class="ll-execution-log"${shouldOpenLog ? " open" : ""}>
                <summary>
                  <span>执行日志</span>
                  <span>${timelineEntries.length} 个节点</span>
                </summary>
                <ol id="aiThinkingStepsList" class="ll-thinking-steps" aria-label="执行日志">${timeline}</ol>
              </details>`
            : ""
        }
      </div>
    </details>
  `;
  restoreBatchDetails(aiThinkingHost);
  if (showActiveBatch) annotationsScroll.scrollTop = scrollTop;
  if (wasBatchHeaderFocused) aiThinkingHost.querySelector(".ll-send-batch-head")?.focus({ preventScroll: true });
  updateBatchActions();

  const card = document.getElementById("aiThinkingCard");
  card?.addEventListener("toggle", () => {
    if (aiThinkingState) aiThinkingState.open = card.open;
  });
  document.getElementById("stopAiRevisionBtn")?.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    stopAiRevision();
  });
  document.getElementById("dismissAiThinkingBtn")?.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    aiThinkingState = null;
    renderAiThinkingPanel();
  });
  aiThinkingHost.querySelectorAll("[data-batch-open-file]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const filePath = btn.dataset.batchOpenFile;
      if (filePath) {
        openSourceFile(filePath, {
          switchTab: true,
          lineStart: Number(btn.dataset.lineStart) || 1,
          lineEnd: Number(btn.dataset.lineEnd) || Number(btn.dataset.lineStart) || 1,
        });
      }
    });
  });
  aiThinkingHost.querySelectorAll("[data-summary-ann-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const annotationId = btn.dataset.summaryAnnId;
      if (annotationId) selectAnnotation(annotationId, { scrollPdf: true, scrollCard: true });
    });
  });

  if (scrollIntoView) {
    requestAnimationFrame(() => {
      aiThinkingHost.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }
}

function appendLiveReasoningDelta(round, delta) {
  if (!aiThinkingState || !delta) return;
  let last = aiThinkingState.entries.at(-1);
  if (!last || last.kind !== "reasoning" || last.round !== round) {
    last = {
      id: ++aiThinkingEntrySeq,
      kind: "reasoning",
      round,
      text: delta,
    };
    aiThinkingState.entries.push(last);
    renderAiThinkingPanel();
  } else {
    last.text += delta;
    const pre = aiThinkingHost?.querySelector(`[data-reasoning-entry="${last.id}"]`);
    if (pre) {
      pre.textContent = last.text;
      pre.scrollTop = pre.scrollHeight;
    } else {
      renderAiThinkingPanel();
    }
  }
}

function handleAiRevisionEvent(evt) {
  if (!aiThinkingState || !evt || typeof evt !== "object") return;
  const type = evt.type;
  if (type === "heartbeat") return;

  if (type === "status") {
    aiThinkingState.detail = evt.detail || aiThinkingState.detail;
    renderAiThinkingPanel();
    return;
  }
  if (type === "agent_round") {
    aiThinkingState.round = Number(evt.round) || aiThinkingState.round;
    if (evt.maxRounds) aiThinkingState.maxRounds = Number(evt.maxRounds);
    if (typeof evt.toolCalls === "number") aiThinkingState.toolCalls = evt.toolCalls;
    if (evt.maxToolCalls) aiThinkingState.maxToolCalls = Number(evt.maxToolCalls);
    aiThinkingState.detail = evt.detail || `第 ${aiThinkingState.round} 轮执行中…`;
    renderAiThinkingPanel();
    return;
  }
  if (type === "thinking_delta") {
    const r = Number(evt.round) || aiThinkingState.round || 1;
    aiThinkingState.detail = `第 ${r} 轮模型处理中…`;
    appendLiveReasoningDelta(r, String(evt.delta || ""));
    return;
  }
  if (type === "model_thought") {
    const text = String(evt.text || "").trim();
    if (text) {
      aiThinkingState.entries.push({
        id: ++aiThinkingEntrySeq,
        kind: "thought",
        round: Number(evt.round) || aiThinkingState.round,
        text,
      });
      renderAiThinkingPanel();
    }
    return;
  }
  if (type === "agent_progress") {
    if (evt.round) aiThinkingState.round = Number(evt.round);
    if (evt.maxRounds) aiThinkingState.maxRounds = Number(evt.maxRounds);
    if (typeof evt.toolCalls === "number") aiThinkingState.toolCalls = evt.toolCalls;
    const phase = String(evt.phase || "").trim();
    const completed = String(evt.completed || "").trim();
    const next = String(evt.next || "").trim();
    const last = aiThinkingState.entries.at(-1);
    if (!last || last.kind !== "progress" || last.phase !== phase || last.completed !== completed || last.next !== next) {
      aiThinkingState.entries.push({
        id: ++aiThinkingEntrySeq,
        kind: "progress",
        round: Number(evt.round) || aiThinkingState.round,
        phase,
        completed,
        next,
      });
    }
    if (phase) aiThinkingState.detail = next ? `${phase} · ${next}` : phase;
    renderAiThinkingPanel();
    return;
  }
  if (type === "tool_started") {
    if (typeof evt.toolCalls === "number") aiThinkingState.toolCalls = evt.toolCalls;
    if (evt.maxToolCalls) aiThinkingState.maxToolCalls = Number(evt.maxToolCalls);
    const label = String(evt.label || evt.tool || "执行工具");
    aiThinkingState.detail = `${label}…`;
    aiThinkingState.entries.push({
      id: ++aiThinkingEntrySeq,
      kind: "tool",
      tool: evt.tool || "",
      label,
      round: Number(evt.round) || aiThinkingState.round,
      running: true,
      ok: true,
      summary: "",
    });
    renderAiThinkingPanel();
    return;
  }
  if (type === "tool_finished") {
    if (typeof evt.toolCalls === "number") aiThinkingState.toolCalls = evt.toolCalls;
    const matching = [...aiThinkingState.entries]
      .reverse()
      .find((item) => item.kind === "tool" && item.running && item.tool === (evt.tool || ""));
    if (matching) {
      matching.running = false;
      matching.ok = evt.ok !== false;
      matching.summary = String(evt.summary || "");
    } else {
      aiThinkingState.entries.push({
        id: ++aiThinkingEntrySeq,
        kind: "tool",
        tool: evt.tool || "",
        label: String(evt.label || evt.tool || "工具调用"),
        round: Number(evt.round) || aiThinkingState.round,
        running: false,
        ok: evt.ok !== false,
        summary: String(evt.summary || ""),
      });
    }
    renderAiThinkingPanel();
    return;
  }
  if (type === "edit_staged") {
    const file = String(evt.file || "");
    if (file && !aiThinkingState.touchedFiles.includes(file)) {
      aiThinkingState.touchedFiles.push(file);
    }
    aiThinkingState.entries.push({
      id: ++aiThinkingEntrySeq,
      kind: "edit",
      editId: evt.editId || "",
      file,
      reason: String(evt.reason || ""),
      addedLines: Number(evt.addedLines) || 0,
      removedLines: Number(evt.removedLines) || 0,
    });
    renderAiThinkingPanel();
    return;
  }
  if (type === "validation_result") {
    if (Array.isArray(evt.touchedFiles)) {
      evt.touchedFiles.forEach((f) => {
        if (f && !aiThinkingState.touchedFiles.includes(f)) aiThinkingState.touchedFiles.push(f);
      });
    }
    if (!evt.valid && Array.isArray(evt.errors) && evt.errors.length) {
      aiThinkingState.detail = `校验发现问题，正在自动修正：${evt.errors[0]}`;
      renderAiThinkingPanel();
    }
    return;
  }
  if (type === "revision_report" && evt.report) {
    aiThinkingState.entries = aiThinkingState.entries.filter((item) => item.kind !== "report");
    aiThinkingState.entries.push({
      id: ++aiThinkingEntrySeq,
      kind: "report",
      ...evt.report,
    });
    renderAiThinkingPanel();
  }
}

async function readSseStream(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? "";
      if (done && buffer) {
        lines.push(buffer);
        buffer = "";
      }
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line || !line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (!data || data === "[DONE]") continue;
        let parsed = null;
        try {
          parsed = JSON.parse(data);
        } catch {
          continue;
        }
        onEvent(parsed);
      }
      if (done) break;
    }
  } finally {
    reader.releaseLock();
  }
}

function stopAiRevision() {
  if (!isAiRunning || !aiAbortController) return;
  aiAbortController.abort();
}

function renderAnnotationCardHtml({ ann, number }, { appliedView = false } = {}) {
  const sourceText = ann.sourceFile
    ? `${ann.sourceFile}${ann.sourceLineStart ? `:L${ann.sourceLineStart}${ann.sourceLineEnd && ann.sourceLineEnd !== ann.sourceLineStart ? `-${ann.sourceLineEnd}` : ""}` : ""}`
    : "";
  const isApplied = ann.status === "applied";
  const recordKey = `${ann.id}:${ann.status || "pending"}`;
  const isRecordOpen = annRecordOpenState.has(recordKey) ? annRecordOpenState.get(recordKey) : !isApplied;
  const moreMenuHtml = `
    <div class="ll-ann-more">
      <button class="ll-ann-more-btn" type="button" data-act="toggle-menu" aria-haspopup="menu" aria-expanded="false" aria-label="更多操作" title="更多操作">${LUCIDE_ICONS.ellipsis}</button>
      <div class="ll-ann-more-menu" role="menu" hidden>
        <button class="ll-ann-menu-item danger" type="button" role="menuitem" data-act="delete">${LUCIDE_ICONS.trash}<span>删除批注</span></button>
      </div>
    </div>
  `;
  return `
    <article class="ll-ann-card ${isApplied ? "is-applied" : ""} ${appliedView ? "is-jumpable" : ""} ${ann.id === activeAnnotationId ? "is-active" : ""}" data-ann-id="${escapeHtml(ann.id)}" data-color="${escapeHtml(ann.color || "blue")}"${appliedView ? ' data-click-jump="true" title="单击跳转到 PDF 对应位置"' : ""}>
      <div class="ll-ann-card-head">
        <div class="ll-ann-card-meta">
          <span class="ll-ann-num">#${number}</span>
          <span class="ll-ann-meta-sep" aria-hidden="true">·</span>
          <span class="ll-ann-page">P.${ann.page}</span>
          ${
            sourceText
              ? `<span class="ll-ann-meta-sep" aria-hidden="true">·</span><button class="ll-source-link" type="button" data-jump-source="${escapeHtml(ann.sourceFile)}" data-ls="${ann.sourceLineStart || 1}" data-le="${ann.sourceLineEnd || ann.sourceLineStart || 1}" title="跳转到 LaTeX 源码: ${escapeHtml(sourceText)}">${escapeHtml(sourceText)}</button>`
              : ""
          }
        </div>
        <div class="ll-ann-card-head-right">
          <span class="ll-ann-status ${isApplied ? "is-applied" : "is-pending"}">
            ${isApplied ? LUCIDE_ICONS.check : LUCIDE_ICONS.circleDot}
            <span>${isApplied ? "已应用" : "待修改"}</span>
          </span>
          ${appliedView ? moreMenuHtml : ""}
        </div>
      </div>
      ${ann.extractedText ? `<blockquote class="ll-ann-excerpt" title="${escapeHtml(ann.extractedText)}">${escapeHtml(ann.extractedText)}</blockquote>` : ""}
      ${!ann.extractedText && ann.thumbnailBase64 ? `<img class="ll-ann-thumb" src="${ann.thumbnailBase64}" alt="批注区域预览" />` : ""}
      ${
        appliedView
          ? `<div class="ll-ann-comment is-readonly">${escapeHtml(ann.comment || "填写批注")}</div>`
          : `<button class="ll-ann-comment" type="button" data-act="edit" title="编辑批注">${escapeHtml(ann.comment || "填写批注")}</button>`
      }
      ${
        ann.aiExplanation
          ? `<details class="ll-ann-record" data-record-key="${escapeHtml(recordKey)}"${isRecordOpen ? " open" : ""}>
              <summary class="ll-ann-record-summary">${LUCIDE_ICONS.chevronRight}<span>修改记录</span></summary>
              <div class="ll-ann-record-body">${escapeHtml(ann.aiExplanation)}</div>
            </details>`
          : ""
      }
      ${
        appliedView
          ? ""
          : `
            <div class="ll-ann-actions">
              <button class="ll-ann-action-btn" type="button" data-act="jump-pdf">${LUCIDE_ICONS.locate}<span>定位 PDF</span></button>
              <button class="ll-ann-action-btn" type="button" data-act="edit">${LUCIDE_ICONS.pencil}<span>编辑</span></button>
              ${isApplied ? `<button class="ll-ann-action-btn" type="button" data-act="reopen">${LUCIDE_ICONS.rotateCcw}<span>重新打开</span></button>` : ""}
              ${moreMenuHtml}
            </div>
          `
      }
    </article>
  `;
}

function buildAppliedSendBatches(allAnnotations, revisions) {
  const numberedApplied = allAnnotations
    .map((ann, idx) => ({ ann, number: idx + 1 }))
    .filter(({ ann }) => ann.status === "applied");

  const byRevId = new Map();
  numberedApplied.forEach((item) => {
    const rid = item.ann.revisionId || "";
    if (!rid) return;
    if (!byRevId.has(rid)) byRevId.set(rid, []);
    byRevId.get(rid).push(item);
  });

  const sortedRevs = [...(revisions || [])].sort((a, b) =>
    String(b.createdAt || "").localeCompare(String(a.createdAt || ""))
  );

  const matchedAnnIds = new Set();
  const revBatches = [];
  for (const rev of sortedRevs) {
    const meta = rev.agentMeta || {};
    if (meta.source === "fixCompile" || rev.globalInstruction === "自动修复 LaTeX 编译错误") {
      continue;
    }
    const items = byRevId.get(rev.id) || [];
    const hasThinking = Array.isArray(meta.thinkingSteps) && meta.thinkingSteps.length > 0;
    const isGlobalRevise = !rev.rolledBack && (meta.source === "revise" || hasThinking);
    if (!items.length && !isGlobalRevise) {
      continue;
    }
    items.forEach(({ ann }) => matchedAnnIds.add(ann.id));
    revBatches.push({
      batchId: `revision:${rev.id}`,
      revision: rev,
      items,
      isLegacy: false,
    });
  }

  // Assign chronological send numbers: oldest = 1, newest (top) = N
  const totalSends = revBatches.length;
  revBatches.forEach((batch, idx) => {
    batch.sendNumber = totalSends - idx;
  });

  const orphanItems = numberedApplied.filter(({ ann }) => !matchedAnnIds.has(ann.id));
  if (orphanItems.length) {
    revBatches.push({
      batchId: "legacy",
      revision: null,
      items: orphanItems,
      sendNumber: 0,
      isLegacy: true,
    });
  }
  return revBatches;
}

function readAppliedBatchOpenState() {
  try {
    const stored = JSON.parse(localStorage.getItem(batchStorageKey) || "{}");
    return new Map(Object.entries(stored).filter((entry) => typeof entry[1] === "boolean"));
  } catch {
    return new Map();
  }
}

function persistAppliedBatchOpenState() {
  try {
    const archived = [...appliedBatchOpenState].filter(([id]) => !id.startsWith("live:"));
    localStorage.setItem(batchStorageKey, JSON.stringify(Object.fromEntries(archived)));
  } catch {
    // Keep using the in-memory state when storage is unavailable.
  }
}

function isBatchExpanded(batch) {
  return batch.querySelector(".ll-send-batch-head").getAttribute("aria-expanded") === "true";
}

function setBatchExpanded(batch, open) {
  appliedBatchOpenState.set(batch.dataset.batchId, open);
  batch.querySelector(".ll-send-batch-head").setAttribute("aria-expanded", String(open));
  batch.querySelector(".ll-send-batch-body").hidden = !open;
  const preview = batch.querySelector(".ll-send-batch-preview");
  if (preview) preview.hidden = open;
}

function getVisibleBatches() {
  return annotationsScroll.querySelectorAll(".ll-send-batch[data-batch-id]");
}

function updateBatchActions() {
  const batches = annFilter === "applied" ? [...getVisibleBatches()] : [];
  appliedBatchActions.hidden = !batches.length;
  const hasOpen = batches.some(isBatchExpanded);
  const hasClosed = batches.some((batch) => !isBatchExpanded(batch));
  appliedBatchActions.querySelector('[data-batch-action="expand"]').setAttribute("aria-disabled", String(!hasClosed));
  appliedBatchActions.querySelector('[data-batch-action="collapse"]').setAttribute("aria-disabled", String(!hasOpen));
}

annotationsScroll.addEventListener("click", (event) => {
  const header = event.target.closest(".ll-send-batch-head");
  if (!header) return;
  const batch = header.closest("[data-batch-id]");
  setBatchExpanded(batch, !isBatchExpanded(batch));
  persistAppliedBatchOpenState();
  updateBatchActions();
});

appliedBatchActions.addEventListener("click", (event) => {
  const action = event.target.closest("[data-batch-action]");
  if (!action || action.getAttribute("aria-disabled") === "true") return;
  const open = action.dataset.batchAction === "expand";
  const batches = [...getVisibleBatches()];
  const viewportTop = annotationsScroll.getBoundingClientRect().top;
  const anchor = batches.find((batch) => batch.getBoundingClientRect().bottom > viewportTop);
  const anchorTop = anchor && Math.max(0, anchor.getBoundingClientRect().top - viewportTop);
  batches.forEach((batch) => setBatchExpanded(batch, open));
  if (anchor) {
    annotationsScroll.scrollTop += anchor.getBoundingClientRect().top - viewportTop - anchorTop;
  }
  persistAppliedBatchOpenState();
  updateBatchActions();
});

function rememberBatchDetails(host) {
  host.querySelectorAll("[data-batch-id]").forEach((batch) => {
    const state = new Map();
    batch.querySelectorAll("details[data-batch-detail]").forEach((details) => {
      state.set(details.dataset.batchDetail, details.open);
    });
    appliedBatchDetailState.set(batch.dataset.batchId, state);
  });
}

function restoreBatchDetails(host) {
  host.querySelectorAll("[data-batch-id]").forEach((batch) => {
    const state = appliedBatchDetailState.get(batch.dataset.batchId);
    if (!state) return;
    batch.querySelectorAll("details[data-batch-detail]").forEach((details) => {
      if (state.has(details.dataset.batchDetail)) details.open = state.get(details.dataset.batchDetail);
    });
  });
}

function renderBatchGroupHtml({ batchId, title, time, status, metadata, preview, body, defaultOpen }) {
  const open = appliedBatchOpenState.get(batchId) ?? defaultOpen;
  const bodyId = `ll-batch-body-${encodeURIComponent(batchId)}`;
  return `
    <section class="ll-send-batch" data-batch-id="${escapeHtml(batchId)}" aria-label="${escapeHtml(title)}">
      <button class="ll-send-batch-head" type="button" aria-expanded="${open}" aria-controls="${bodyId}">
        <span class="ll-send-batch-chevron">${LUCIDE_ICONS.chevronRight}${LUCIDE_ICONS.chevronDown}</span>
        <span class="ll-send-batch-heading">
          <span class="ll-send-batch-head-left">
            <span class="ll-send-batch-title">${escapeHtml(title)}</span>
            <span class="ll-send-batch-status is-${status.icon}">
              <span aria-hidden="true">${executionStatusIconHtml(status.icon)}</span>${status.label}
            </span>
          </span>
          <span class="ll-send-batch-meta">
            ${time ? `<time datetime="${escapeHtml(time)}">${escapeHtml(formatTime(time))}</time>` : ""}
            <span>${escapeHtml(metadata)}</span>
          </span>
        </span>
      </button>
      ${preview ? `<p class="ll-send-batch-preview"${open ? " hidden" : ""}>${escapeHtml(preview)}</p>` : ""}
      <div id="${bodyId}" class="ll-send-batch-body"${open ? "" : " hidden"}>${body}</div>
    </section>
  `;
}

function renderAppliedBatchHtml(batch, defaultOpen) {
  const cards = batch.items.length
    ? `<div class="ll-send-batch-items">${batch.items.map((item) => renderAnnotationCardHtml(item, { appliedView: true })).join("")}</div>`
    : "";

  const rev = batch.revision;
  const annotationCount = `${batch.items.length} 条批注`;
  if (batch.isLegacy) {
    return renderBatchGroupHtml({
      batchId: batch.batchId,
      title: "历史记录",
      status: { label: "已应用", icon: "success" },
      metadata: annotationCount,
      body: cards,
      defaultOpen,
    });
  }

  const meta = rev.agentMeta || {};
  const steps = Array.isArray(meta.thinkingSteps) ? meta.thinkingSteps.filter(Boolean) : [];
  const diffs = Array.isArray(rev.diffs) ? rev.diffs : [];
  const fileCount = Array.isArray(rev.diffs) ? `${new Set(diffs.map((diff) => diff.file).filter(Boolean)).size} 个文件` : "文件数未记录";
  const touchedFiles = Array.isArray(meta.touchedFiles) ? meta.touchedFiles : [];
  const globalReq = String(rev.globalInstruction || "").trim();
  const summary = renderChangeSummaryHtml({ revision: rev, entries: steps, touchedFiles, items: batch.items, diffs });
  const timeline = steps.filter((step) => step.kind !== "report").map((step, index) =>
    renderAiThinkingStepHtml({ ...step, id: `saved-${index}` })
  ).join("");
  const counters = `轮次 ${meta.rounds ?? "未记录"} · 工具 ${meta.toolCalls ?? "未记录"}`;
  const log = timeline
    ? renderBatchLogHtml(timeline, counters)
    : `<p class="ll-send-batch-log-empty">未记录执行日志</p>`;
  return renderBatchGroupHtml({
    batchId: batch.batchId,
    title: `第 ${batch.sendNumber} 次修改`,
    time: rev.createdAt,
    status: executionStatuses[rev.rolledBack ? "rolledBack" : "done"],
    metadata: `${annotationCount} · ${fileCount}`,
    preview: String(rev.summary || steps.findLast((step) => step.kind === "report")?.summary || "").trim(),
    body: `${summary}${globalReq ? `<p class="ll-send-batch-global">全局要求：${escapeHtml(globalReq)}</p>` : ""}${cards}${log}`,
    defaultOpen,
  });
}

function renderBatchLogHtml(timeline, counters, open = false) {
  return `
    <details class="ll-execution-log ll-batch-log" data-batch-detail="log"${open ? " open" : ""}>
      <summary>
        <span class="ll-batch-log-title">${LUCIDE_ICONS.chevronRight}<span>执行日志</span></span>
        <span>${escapeHtml(counters)}</span>
      </summary>
      <ol class="ll-thinking-steps" aria-label="执行日志">${timeline}</ol>
    </details>`;
}

function renderAnnotationsPanel() {
  const scrollTop = annotationsScroll.scrollTop;
  rememberBatchDetails(annotationsList);
  annotationsList.querySelectorAll("details[data-record-key]").forEach((details) => {
    annRecordOpenState.set(details.dataset.recordKey, details.open);
  });
  if (annFilter !== "pending" && annFilter !== "applied") {
    annFilter = "pending";
  }
  if (aiComposer) {
    aiComposer.hidden = annFilter === "applied";
  }
  annotationsScroll.classList.toggle("is-applied", annFilter === "applied");
  renderDiffPreview();
  const all = project?.annotations || [];
  const pendingAll = all.filter((a) => a.status !== "applied");
  const appliedAll = all.filter((a) => a.status === "applied");
  const appliedBatches = buildAppliedSendBatches(all, project?.revisions || []);

  if (annCountNodes.pending) annCountNodes.pending.textContent = String(pendingAll.length);
  if (annCountNodes.applied) annCountNodes.applied.textContent = String(appliedAll.length || appliedBatches.length);

  tabPendingBadge.textContent = String(pendingAll.length);
  tabPendingBadge.hidden = pendingAll.length === 0;
  updateSendToAiButton();

  if (annFilter === "applied") {
    if (!appliedBatches.length) {
      annotationsList.innerHTML = `
        <div class="ll-empty-state">
          <div class="ll-empty-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 9h8"/><path d="M8 13h5"/></svg>
          </div>
          <p class="ll-empty-title">暂无已完成修改</p>
          <p class="ll-empty-desc">每次修改的变更摘要与执行记录会按由新到旧归档在此处</p>
        </div>
      `;
      renderAiThinkingPanel();
      return;
    }

    annotationsList.innerHTML = appliedBatches
      .map((batch, index) => renderAppliedBatchHtml(batch, index === 0 && !["running", "error"].includes(aiThinkingState?.status)))
      .join("");
    restoreBatchDetails(annotationsList);

    annotationsList.querySelectorAll("[data-batch-open-file]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const filePath = btn.dataset.batchOpenFile;
        if (filePath) {
          openSourceFile(filePath, {
            switchTab: true,
            lineStart: Number(btn.dataset.lineStart) || 1,
            lineEnd: Number(btn.dataset.lineEnd) || Number(btn.dataset.lineStart) || 1,
          });
        }
      });
    });
    annotationsList.querySelectorAll("[data-summary-ann-id]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const annotationId = btn.dataset.summaryAnnId;
        if (annotationId) selectAnnotation(annotationId, { scrollPdf: true, scrollCard: true });
      });
    });
  } else {
    const visible = all
      .map((ann, idx) => ({ ann, number: idx + 1 }))
      .filter(({ ann }) => {
        if (annFilter === "pending") return ann.status !== "applied";
        return true;
      });

    if (!visible.length) {
      const emptyTitle = annFilter === "pending" ? "暂无待修改批注" : "暂无批注";
      const emptyDesc = "在左侧 PDF 选中文本后点击「批注」，或直接填写下方全局修改要求";
      annotationsList.innerHTML = `
        <div class="ll-empty-state">
          <div class="ll-empty-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 9h8"/><path d="M8 13h5"/></svg>
          </div>
          <p class="ll-empty-title">${emptyTitle}</p>
          <p class="ll-empty-desc">${emptyDesc}</p>
        </div>
      `;
      renderAiThinkingPanel();
      return;
    }

    annotationsList.innerHTML = visible.map((item) => renderAnnotationCardHtml(item)).join("");
  }

  annotationsList.querySelectorAll(".ll-ann-card").forEach((card) => {
    const annId = card.dataset.annId;
    const ann = all.find((a) => a.id === annId);
    if (!ann) return;

    if (card.dataset.clickJump === "true") {
      card.addEventListener("click", (e) => {
        if (e.target.closest("button, a, summary, .ll-ann-record, .ll-ann-more")) return;
        closeAllAnnotationMenus();
        selectAnnotation(annId, { scrollPdf: true });
      });
    }

    card.querySelector("[data-jump-source]")?.addEventListener("click", (e) => {
      e.stopPropagation();
      closeAllAnnotationMenus();
      const b = e.currentTarget;
      openSourceFile(b.dataset.jumpSource, {
        switchTab: true,
        lineStart: Number(b.dataset.ls) || 1,
        lineEnd: Number(b.dataset.le) || 1,
      });
    });

    card.querySelector('[data-act="jump-pdf"]')?.addEventListener("click", () => {
      closeAllAnnotationMenus();
      selectAnnotation(annId, { scrollPdf: true });
    });

    card.querySelectorAll('[data-act="edit"]').forEach((button) => {
      button.addEventListener("click", () => {
        closeAllAnnotationMenus();
        const { left, top } = button.getBoundingClientRect();
        openEditBoxPopover(ann, left - 370, top);
      });
    });

    card.querySelector('[data-act="reopen"]')?.addEventListener("click", async () => {
      closeAllAnnotationMenus();
      const res = await apiFetch("/api/project/annotations/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: projectId, annotationId: annId, updates: { status: "pending" } }),
      });
      project.annotations = res.annotations;
      renderAnnotationBoxesOnPdf();
      renderAnnotationsPanel();
    });

    const moreBtn = card.querySelector('[data-act="toggle-menu"]');
    const moreMenu = card.querySelector(".ll-ann-more-menu");
    moreBtn?.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = moreMenu.hidden;
      closeAllAnnotationMenus();
      if (willOpen) {
        moreMenu.hidden = false;
        moreBtn.setAttribute("aria-expanded", "true");
        const scrollRect = annotationsScroll?.getBoundingClientRect();
        const menuRect = moreMenu.getBoundingClientRect();
        if (scrollRect && menuRect.bottom > scrollRect.bottom - 4) {
          moreMenu.classList.add("open-up");
        }
      }
    });

    card.querySelector('[data-act="delete"]')?.addEventListener("click", async (e) => {
      e.stopPropagation();
      closeAllAnnotationMenus();
      const res = await apiFetch("/api/project/annotations/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: projectId, annotationId: annId }),
      });
      project.annotations = res.annotations;
      renderAnnotationBoxesOnPdf();
      renderAnnotationsPanel();
    });
  });

  renderAiThinkingPanel();
  if (annFilter === "applied") annotationsScroll.scrollTop = scrollTop;
}

async function sendAggregatedToAi() {
  if (isAiRunning) return;
  const pending = (project?.annotations || []).filter((a) => a.status !== "applied" && (a.comment || "").trim());
  const globalInstruction = globalInstructionInput.value.trim();
  if (!pending.length && !globalInstruction) {
    showToast("请先在 PDF 中添加批注，或填写全局修改要求", { error: true });
    return;
  }

  // Keep the live execution record in the panel's single scroll container.
  switchRightTab("annotations");
  if (annFilter !== "pending") {
    setAnnFilter("pending");
  }

  isAiRunning = true;
  aiAbortController = new AbortController();
  aiThinkingState = {
    batchId: `live:${crypto.getRandomValues(new Uint32Array(2)).join("-")}`,
    startedAt: new Date().toISOString(),
    annotationCount: pending.length,
    status: "running",
    round: 0,
    maxRounds: 24,
    toolCalls: 0,
    maxToolCalls: 60,
    detail: "正在启动修改任务…",
    open: true,
    touchedFiles: [],
    entries: [],
    summary: "",
    error: "",
  };
  updateSendToAiButton();
  renderAiThinkingPanel({ scrollIntoView: true });

  try {
    const dryRun = previewBeforeApplyToggle.checked;
    const response = await fetch("/api/project/ai-revise", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      signal: aiAbortController.signal,
      body: JSON.stringify({
        id: projectId,
        annotationIds: pending.map((a) => a.id),
        globalInstruction,
        profileId: composerModelSelect.value || "",
        dryRun,
        autoCompile: autoCompileToggle.checked,
        stream: true,
      }),
    });

    const contentType = response.headers.get("Content-Type") || "";
    let res = null;
    let streamError = null;

    if (!response.ok) {
      const text = await response.text();
      let errData = null;
      try {
        errData = text ? JSON.parse(text) : null;
      } catch {
        errData = null;
      }
      throw new Error((errData && errData.error) || `请求失败 (${response.status})`);
    }

    if (contentType.includes("text/event-stream") && response.body) {
      await readSseStream(response, (evt) => {
        if (evt.type === "complete") {
          res = evt.result;
        } else if (evt.type === "error") {
          streamError = new Error(evt.error || "AI 修改失败");
        } else {
          handleAiRevisionEvent(evt);
        }
      });
      if (streamError) throw streamError;
      if (!res) throw new Error("未收到修改结果，连接可能已中断。");
    } else {
      res = await response.json();
    }

    if (res.dryRun) {
      pendingDiffPreview = {
        ...res,
        globalInstruction,
      };
      if (aiThinkingState) {
        aiThinkingState.status = "done";
        if (Array.isArray(res.diffs)) {
          res.diffs.forEach((d) => {
            if (d?.file && !aiThinkingState.touchedFiles.includes(d.file)) {
              aiThinkingState.touchedFiles.push(d.file);
            }
          });
        }
        aiThinkingState.summary = res.summary || "";
        aiThinkingState.diffs = Array.isArray(res.diffs) ? res.diffs : [];
        aiThinkingState.detail = `执行完成（涉及 ${(res.diffs || []).length} 个文件），请在上方确认 Diff 预览`;
      }
      renderDiffPreview();
      renderAiThinkingPanel();
      showToast("已生成 Diff 预览，请确认后应用");
    } else {
      // Clear thinking panel from Pending view immediately once modification is complete;
      // full thinking steps are persisted and displayed in the Applied (已完成) tab.
      aiThinkingState = null;
      pendingDiffPreview = null;
      globalInstructionInput.value = "";
      showToast(res.compileResult?.status === "error" ? "已修改源码，但编译存在错误，请查看编译日志" : `已完成修改：${res.summary}`, {
        error: res.compileResult?.status === "error",
        duration: 4200,
      });
      await loadProject({ reloadPdf: true, keepScroll: true });
      if (res.compileResult?.status === "error") {
        switchRightTab("compile");
      }
    }
  } catch (err) {
    if (err && err.name === "AbortError") {
      if (aiThinkingState) {
        aiThinkingState.status = "cancelled";
        aiThinkingState.detail = "已停止本次 AI 修改，未写入磁盘。";
      }
      showToast("已停止修改");
    } else {
      if (aiThinkingState) {
        aiThinkingState.status = "error";
        appliedBatchOpenState.delete(aiThinkingState.batchId);
        aiThinkingState.open = true;
        aiThinkingState.error = err?.message || "修改失败";
        aiThinkingState.detail = `修改失败：${aiThinkingState.error}`;
      }
      showToast(err?.message || "AI 修改失败", { error: true, duration: 4800 });
    }
  } finally {
    isAiRunning = false;
    aiAbortController = null;
    renderAnnotationsPanel();
  }
}

async function applyPreviewedEdits() {
  if (!pendingDiffPreview) return;
  const btn = document.getElementById("confirmApplyPreviewBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "正在应用并重编译…";
  }
  try {
    const res = await apiFetch("/api/project/ai-apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id: projectId,
        summary: pendingDiffPreview.summary,
        edits: pendingDiffPreview.edits,
        annotationIds: pendingDiffPreview.annotationIds,
        annotationResponses: pendingDiffPreview.annotationResponses,
        globalInstruction: pendingDiffPreview.globalInstruction || "",
        autoCompile: autoCompileToggle.checked,
        agentMeta: pendingDiffPreview.agentMeta || null,
      }),
    });
    pendingDiffPreview = null;
    aiThinkingState = null;
    globalInstructionInput.value = "";
    showToast("修改已应用并重新编译 PDF");
    await loadProject({ reloadPdf: true, keepScroll: true });
    if (res.compileResult?.status === "error") {
      switchRightTab("compile");
    }
  } catch (err) {
    showToast(err.message, { error: true });
  }
}

sendToAiBtn.addEventListener("click", sendAggregatedToAi);
globalInstructionInput.addEventListener("input", updateSendToAiButton);

// === Source File Editor ===
let gutterMeasureMirror = null;
let gutterResizeTimer = null;

function ensureGutterMirror() {
  if (gutterMeasureMirror) return gutterMeasureMirror;
  const div = document.createElement("div");
  div.setAttribute("aria-hidden", "true");
  div.style.position = "fixed";
  div.style.top = "-99999px";
  div.style.left = "-99999px";
  div.style.visibility = "hidden";
  div.style.pointerEvents = "none";
  div.style.boxSizing = "border-box";
  document.body.appendChild(div);
  gutterMeasureMirror = div;
  return div;
}

function updateSourceGutter() {
  const lines = sourceCodeEditor.value.split("\n");
  const hlStart = sourceHighlightRange?.start || 0;
  const hlEnd = sourceHighlightRange?.end || 0;

  let heights = null;
  if (sourceCodeEditor.clientWidth > 0) {
    const cs = window.getComputedStyle(sourceCodeEditor);
    const padL = parseFloat(cs.paddingLeft) || 0;
    const padR = parseFloat(cs.paddingRight) || 0;
    const contentW = Math.max(40, sourceCodeEditor.clientWidth - padL - padR);
    const mirror = ensureGutterMirror();
    mirror.style.width = `${contentW}px`;
    mirror.style.fontFamily = cs.fontFamily;
    mirror.style.fontSize = cs.fontSize;
    mirror.style.lineHeight = cs.lineHeight;
    mirror.style.tabSize = cs.tabSize || "2";
    mirror.style.whiteSpace = "pre-wrap";
    mirror.style.overflowWrap = "anywhere";
    mirror.style.wordBreak = "break-word";

    const frag = document.createDocumentFragment();
    for (let i = 0; i < lines.length; i += 1) {
      const row = document.createElement("div");
      row.textContent = lines[i] === "" ? "\u200b" : lines[i];
      frag.appendChild(row);
    }
    mirror.replaceChildren(frag);
    heights = Array.from(mirror.children, (el) => el.getBoundingClientRect().height);
    mirror.replaceChildren();
  }

  sourceLineGutter.innerHTML = lines
    .map((_, i) => {
      const n = i + 1;
      const hl = hlStart > 0 && n >= hlStart && n <= hlEnd;
      const hStyle = heights && heights[i] ? ` style="height:${heights[i].toFixed(2)}px"` : "";
      return `<span class="gutter-line${hl ? " hl" : ""}" data-line="${n}"${hStyle}>${n}</span>`;
    })
    .join("");
  sourceLineGutter.scrollTop = sourceCodeEditor.scrollTop;
}

if (typeof ResizeObserver !== "undefined") {
  const editorResizeObserver = new ResizeObserver(() => {
    window.clearTimeout(gutterResizeTimer);
    gutterResizeTimer = window.setTimeout(() => updateSourceGutter(), 40);
  });
  editorResizeObserver.observe(sourceCodeEditor);
}

sourceCodeEditor.addEventListener("input", () => {
  sourceHighlightRange = null;
  updateSourceGutter();
});
sourceCodeEditor.addEventListener("scroll", () => {
  sourceLineGutter.scrollTop = sourceCodeEditor.scrollTop;
});

async function openSourceFile(relPath, { switchTab = false, lineStart = 0, lineEnd = 0 } = {}) {
  try {
    const data = await apiFetch(`/api/project/file?id=${encodeURIComponent(projectId)}&path=${encodeURIComponent(relPath)}`);
    currentSourcePath = data.path;
    sourceFileSelect.value = currentSourcePath;
    sourceCodeEditor.value = data.content || "";
    sourceHighlightRange = lineStart > 0 ? { start: lineStart, end: lineEnd || lineStart } : null;
    renderFileSelectors();
    if (switchTab) switchRightTab("source");
    requestAnimationFrame(() => {
      updateSourceGutter();
      if (lineStart > 0) {
        const lineEl = sourceLineGutter.querySelector(`.gutter-line[data-line="${lineStart}"]`);
        const targetTop = lineEl ? Math.max(0, lineEl.offsetTop - 96) : Math.max(0, (lineStart - 6) * 19.2);
        sourceCodeEditor.scrollTop = targetTop;
        sourceLineGutter.scrollTop = targetTop;
      }
    });
  } catch (err) {
    showToast(err.message, { error: true });
  }
}

sourceFileSelect.addEventListener("change", () => openSourceFile(sourceFileSelect.value, { switchTab: false }));

async function saveCurrentSource({ recompile = false } = {}) {
  if (!currentSourcePath) return;
  sourceSaveBtn.disabled = true;
  sourceSaveCompileBtn.disabled = true;
  try {
    await apiFetch("/api/project/file", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id: projectId,
        path: currentSourcePath,
        content: sourceCodeEditor.value,
        recompile,
      }),
    });
    showToast(recompile ? "源码已保存并重新编译" : "源码已保存");
    if (recompile) {
      await loadProject({ reloadPdf: true, keepScroll: true });
    }
  } catch (err) {
    showToast(err.message, { error: true });
  } finally {
    sourceSaveBtn.disabled = false;
    sourceSaveCompileBtn.disabled = false;
  }
}

sourceSaveBtn.addEventListener("click", () => saveCurrentSource({ recompile: false }));
sourceSaveCompileBtn.addEventListener("click", () => saveCurrentSource({ recompile: true }));

// === Compile & Logs ===
function setCompileStatusBadge(state, text) {
  compileStatusBadge.className = "ll-status-badge";
  if (state) compileStatusBadge.classList.add(state);
  const textNode = compileStatusBadge.querySelector(".ll-status-text");
  if (textNode) {
    textNode.textContent = text;
  } else {
    compileStatusBadge.textContent = text;
  }
}

function renderCompileTab() {
  const info = project?.compileInfo || {};
  const status = info.status || "never";
  const engine = info.engineUsed || "";
  if (status === "success") {
    setCompileStatusBadge("is-ok", engine === "builtin_preview" ? "内置预览" : engine || "已编译");
  } else if (status === "warning") {
    setCompileStatusBadge("is-warn", "有警告");
  } else if (status === "error") {
    setCompileStatusBadge("is-err", "编译失败");
  } else {
    setCompileStatusBadge("", "未编译");
  }

  previewModeBanner.hidden = !info.isFallbackPreview;
  compileTimeLabel.textContent = info.compiledAt ? `${formatTime(info.compiledAt)} · 耗时 ${info.elapsedSeconds || 0}s` : "";
  compileLogPre.textContent = info.log || "尚未执行编译。";

  const errors = info.errors || [];
  const warnings = info.warnings || [];
  aiFixCompileBtn.hidden = status !== "error" && errors.length === 0;
  if (errors.length || warnings.length) {
    compileErrorsBox.hidden = false;
    compileErrorsList.innerHTML = [
      ...errors.map(
        (e) => `<button class="ll-error-item" type="button" data-err-file="${escapeHtml(e.file)}" data-err-line="${e.line || 1}"><b>Error · ${escapeHtml(e.file)}:${e.line || "?"}</b><span>${escapeHtml(e.message)}</span></button>`
      ),
      ...warnings.map(
        (w) => `<div class="ll-error-item warn"><b>Warning</b><span>${escapeHtml(w.message)}</span></div>`
      ),
    ].join("");
    compileErrorsList.querySelectorAll("[data-err-file]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openSourceFile(btn.dataset.errFile, { switchTab: true, lineStart: Number(btn.dataset.errLine) || 1 });
      });
    });
  } else {
    compileErrorsBox.hidden = true;
    compileErrorsList.innerHTML = "";
  }
}

async function runCompile() {
  if (isCompiling) return;
  isCompiling = true;
  compileBtn.disabled = true;
  compileTabRunBtn.disabled = true;
  compileBtn.classList.add("is-compiling");
  compileBtn.title = "编译中…";
  compileBtn.setAttribute("aria-label", "编译中…");
  compileBtn.setAttribute("aria-busy", "true");
  setCompileStatusBadge("is-compiling", "编译中…");
  try {
    const res = await apiFetch("/api/project/compile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: projectId }),
    });
    project = res.project;
    renderCompileTab();
    if (project.hasPdf) {
      emptyPdfState.hidden = true;
      await loadAndRenderPdf({ keepScroll: true });
    }
    showToast(res.compileInfo.status === "error" ? "编译出现错误，请查看编译日志" : "PDF 编译完成", {
      error: res.compileInfo.status === "error",
    });
  } catch (err) {
    renderCompileTab();
    showToast(err.message, { error: true });
  } finally {
    isCompiling = false;
    compileBtn.disabled = false;
    compileTabRunBtn.disabled = false;
    compileBtn.classList.remove("is-compiling");
    compileBtn.title = "编译 LaTeX 为 PDF（快捷键 Ctrl+Enter）";
    compileBtn.setAttribute("aria-label", "编译 PDF");
    compileBtn.setAttribute("aria-busy", "false");
  }
}

compileBtn.addEventListener("click", runCompile);
compileTabRunBtn.addEventListener("click", runCompile);

compileMainTexSelect.addEventListener("change", async () => {
  await apiFetch("/api/project/update", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: projectId, mainTex: compileMainTexSelect.value }),
  });
  showToast(`主文件已切换为 ${compileMainTexSelect.value}`);
  await loadProject({ reloadPdf: false });
});

compileEngineSelect.addEventListener("change", async () => {
  await apiFetch("/api/project/update", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: projectId, compiler: compileEngineSelect.value }),
  });
  showToast(`编译引擎已切换为 ${compileEngineSelect.value}`);
});

aiFixCompileBtn.addEventListener("click", async () => {
  aiFixCompileBtn.disabled = true;
  aiFixCompileBtn.textContent = "正在修复编译错误…";
  try {
    await apiFetch("/api/project/ai-fix-compile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: projectId, profileId: composerModelSelect.value || "" }),
    });
    showToast("已修复编译错误并重新编译");
    await loadProject({ reloadPdf: true, keepScroll: true });
  } catch (err) {
    showToast(err.message, { error: true });
  } finally {
    aiFixCompileBtn.disabled = false;
    aiFixCompileBtn.textContent = "修复编译错误";
  }
});

// === Main-pane Full Diff Viewer ===
function closeMainDiffViewer() {
  if (!mainDiffViewer) return;
  mainDiffViewer.hidden = true;
  activeMainDiffState = null;
}

function renderMainDiffViewer() {
  if (!activeMainDiffState || !mainDiffViewer) return;
  const { title, meta, summary, diffs, revisionId, canRollback, activeFileIndex } = activeMainDiffState;
  const safeIdx = Math.max(0, Math.min(activeFileIndex || 0, Math.max(0, diffs.length - 1)));
  activeMainDiffState.activeFileIndex = safeIdx;
  const activeDiff = diffs[safeIdx] || null;

  mainDiffTitle.textContent = title || "变更对比";
  mainDiffTitle.title = title || "";
  mainDiffMeta.textContent = meta || "";

  if (activeDiff && activeDiff.file) {
    mainDiffOpenSourceBtn.hidden = false;
  } else {
    mainDiffOpenSourceBtn.hidden = true;
  }

  if (revisionId && canRollback) {
    mainDiffRollbackBtn.hidden = false;
    mainDiffRollbackBtn.disabled = false;
  } else {
    mainDiffRollbackBtn.hidden = true;
  }

  if (diffs.length > 1) {
    mainDiffFileTabs.hidden = false;
    mainDiffFileTabs.innerHTML = diffs
      .map(
        (d, idx) => `
        <button class="ll-main-diff-tab ${idx === safeIdx ? "active" : ""}" type="button" role="tab" aria-selected="${idx === safeIdx}" data-main-diff-tab="${idx}">
          <span>${escapeHtml(d.file)}</span>
          <span class="ll-history-stat-add">+${d.addedLines || 0}</span>
          <span class="ll-history-stat-del">-${d.removedLines || 0}</span>
        </button>
      `
      )
      .join("");
    mainDiffFileTabs.querySelectorAll("[data-main-diff-tab]").forEach((tabBtn) => {
      tabBtn.addEventListener("click", () => {
        activeMainDiffState.activeFileIndex = Number(tabBtn.dataset.mainDiffTab) || 0;
        renderMainDiffViewer();
      });
    });
  } else {
    mainDiffFileTabs.hidden = true;
    mainDiffFileTabs.innerHTML = "";
  }

  const summaryHtml = summary ? `<div class="ll-main-diff-summary">${escapeHtml(summary)}</div>` : "";
  const diffHtml = activeDiff
    ? `
      <div class="ll-main-diff-card">
        <div class="ll-main-diff-card-head">
          <span>${escapeHtml(activeDiff.file)}</span>
          <span class="ll-diff-file-right">
            <span class="ll-history-stat-add">+${activeDiff.addedLines || 0}</span>
            <span class="ll-history-stat-del">-${activeDiff.removedLines || 0}</span>
          </span>
        </div>
        ${renderGitHubDiffTableHtml(activeDiff.unifiedDiff)}
      </div>
    `
    : `<div class="ll-udiff-empty">无变更内容</div>`;

  mainDiffBody.innerHTML = `${summaryHtml}${diffHtml}`;
  mainDiffViewer.hidden = false;
}

function openMainDiffViewer({ title, meta = "", summary = "", diffs = [], revisionId = "", canRollback = false, activeFileIndex = 0 }) {
  activeMainDiffState = {
    title,
    meta,
    summary,
    diffs: Array.isArray(diffs) ? diffs : [],
    revisionId,
    canRollback,
    activeFileIndex,
  };
  renderMainDiffViewer();
}

mainDiffCloseBtn?.addEventListener("click", closeMainDiffViewer);

mainDiffOpenSourceBtn?.addEventListener("click", () => {
  const activeDiff = activeMainDiffState?.diffs?.[activeMainDiffState.activeFileIndex || 0];
  if (!activeDiff?.file) return;
  const lineStart = getFirstDiffLineNumber(activeDiff.unifiedDiff);
  openSourceFile(activeDiff.file, { switchTab: true, lineStart });
});

mainDiffRollbackBtn?.addEventListener("click", async () => {
  if (!activeMainDiffState?.revisionId) return;
  const ok = await executeRollback(activeMainDiffState.revisionId, mainDiffRollbackBtn);
  if (ok) {
    closeMainDiffViewer();
  }
});

// === Revision History & Rollback ===
async function executeRollback(revisionId, triggerBtn = null) {
  if (!window.confirm("确定恢复到此次修改之前的源码状态并重新编译吗？")) return false;
  if (triggerBtn) triggerBtn.disabled = true;
  try {
    await apiFetch("/api/project/revision/rollback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: projectId, revisionId, recompile: true }),
    });
    showToast("已回滚源码并重新编译 PDF");
    await loadProject({ reloadPdf: true, keepScroll: true });
    return true;
  } catch (err) {
    if (triggerBtn) triggerBtn.disabled = false;
    showToast(err.message, { error: true });
    return false;
  }
}

function resolveRevisionMarkers(revs) {
  if (!revs.length) return { latestRevId: "", currentRevId: "" };
  const latestRevId = revs[0].id || "";

  let latestRollback = null;
  let latestRollbackIndex = -1;
  revs.forEach((rev, idx) => {
    if (!rev.rolledBack) return;
    const ts = rev.rolledBackAt || "";
    if (!latestRollback || (ts && ts > (latestRollback.rolledBackAt || ""))) {
      latestRollback = rev;
      latestRollbackIndex = idx;
    }
  });

  if (!latestRollback) {
    return { latestRevId, currentRevId: latestRevId };
  }

  const latestCreatedAt = revs[0].createdAt || "";
  const latestRollbackAt = latestRollback.rolledBackAt || "";
  if (!revs[0].rolledBack && latestRollbackAt && latestCreatedAt > latestRollbackAt) {
    return { latestRevId, currentRevId: latestRevId };
  }

  const restoredBaseline = revs.slice(latestRollbackIndex + 1).find((rev) => !rev.rolledBack);
  return { latestRevId, currentRevId: restoredBaseline?.id || "" };
}

function formatHistoryDateGroup(isoStr) {
  const pad = (n) => String(n).padStart(2, "0");
  const d = isoStr ? new Date(isoStr) : null;
  if (!d || Number.isNaN(d.getTime())) {
    return { key: "unknown", label: "未知日期" };
  }
  const key = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const now = new Date();
  const todayKey = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  const yesterdayKey = `${yesterday.getFullYear()}-${pad(yesterday.getMonth() + 1)}-${pad(yesterday.getDate())}`;
  if (key === todayKey) return { key, label: `今天 · ${key}` };
  if (key === yesterdayKey) return { key, label: `昨天 · ${key}` };
  return { key, label: key };
}

function formatTimeHM(isoStr) {
  if (!isoStr) return "—";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return "—";
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatRevisionCommitText(rev) {
  const raw = String(rev.summary || "").replace(/\s+/g, " ").trim();
  const diffs = rev.diffs || [];
  if (!raw) {
    const fallbackFile = diffs[0]?.file || "源码";
    return {
      title: diffs.length > 1 ? `更新 ${fallbackFile} 等 ${diffs.length} 个文件` : `更新 ${fallbackFile}`,
      brief: "",
      full: "",
      hasExtra: Boolean((rev.globalInstruction || "").trim() || (rev.annotationResponses || []).some((r) => r?.explanation)),
      responses: [],
    };
  }

  const splitMatch = raw.match(/^(.{6,72}?)[：:。；;]\s*(.+)$/);
  let title = raw;
  let brief = "";
  if (splitMatch) {
    title = splitMatch[1].trim();
    brief = splitMatch[2].trim();
  } else if (raw.length > 56) {
    let cut = raw.slice(0, 54);
    if (/[A-Za-z0-9]$/.test(cut) && /^[A-Za-z0-9]/.test(raw.slice(54))) {
      cut = cut.replace(/[A-Za-z0-9]+$/, "");
    }
    title = `${cut.trim()}…`;
    brief = raw;
  }

  const responses = Array.isArray(rev.annotationResponses)
    ? rev.annotationResponses.filter((r) => r && (r.explanation || "").trim())
    : [];
  const hasExtra = Boolean(
    brief.length > 72 ||
    title !== raw ||
    (rev.globalInstruction || "").trim() ||
    responses.length > 0
  );

  return { title, brief, full: raw, hasExtra, responses };
}

function renderHistoryTab() {
  const revs = project?.revisions || [];
  if (!revs.length) {
    historyScroll.innerHTML = `
      <div class="ll-empty-state">
        <div class="ll-empty-icon" aria-hidden="true">${LUCIDE_ICONS.history}</div>
        <p class="ll-empty-title">暂无修改历史</p>
        <p class="ll-empty-desc">应用修改前会自动保存快照，支持对比 Diff 与回滚</p>
      </div>
    `;
    return;
  }

  const { latestRevId, currentRevId } = resolveRevisionMarkers(revs);

  // Group revisions by natural calendar date preserving chronological order
  const groups = [];
  const groupMap = new Map();
  revs.forEach((rev) => {
    const { key, label } = formatHistoryDateGroup(rev.createdAt);
    let group = groupMap.get(key);
    if (!group) {
      group = { key, label, items: [] };
      groupMap.set(key, group);
      groups.push(group);
    }
    group.items.push(rev);
  });

  historyScroll.innerHTML = groups
    .map(
      (group) => `
      <section class="ll-history-date-group" aria-label="${escapeHtml(group.label)}">
        <header class="ll-history-date-header">
          <span>${escapeHtml(group.label)}</span>
          <span class="ll-history-date-count">${group.items.length} 条记录</span>
        </header>
        ${group.items
          .map((rev) => {
            const isLatest = rev.id === latestRevId;
            const isCurrent = rev.id === currentRevId;
            const isRolledBack = Boolean(rev.rolledBack);
            const diffs = rev.diffs || [];
            const annCount = (rev.annotationIds || []).length;
            const totalAdd = diffs.reduce((acc, d) => acc + (Number(d.addedLines) || 0), 0);
            const totalDel = diffs.reduce((acc, d) => acc + (Number(d.removedLines) || 0), 0);
            const commit = formatRevisionCommitText(rev);
            const isExpanded = historySummaryExpandedState.has(rev.id);

            const statusParts = [];
            if (isCurrent) {
              statusParts.push(`<span class="ll-history-state is-current"><span class="ll-history-state-dot" aria-hidden="true"></span><span>当前版本</span></span>`);
            }
            if (isLatest) {
              statusParts.push(`<span class="ll-history-state is-latest">最新记录</span>`);
            }
            if (isRolledBack) {
              statusParts.push(`<span class="ll-history-state is-rolled-back">${LUCIDE_ICONS.rotateCcw}<span>已回滚</span></span>`);
            }

            const metaItems = [
              ...statusParts,
              `<span>${annCount} 条批注</span>`,
              `<span>${diffs.length} 个文件</span>`,
              `<span class="ll-history-stat-add">+${totalAdd}</span> <span class="ll-history-stat-del">-${totalDel}</span>`,
            ];

            const extraDetailsHtml = isExpanded
              ? `
                ${commit.full ? `<p class="ll-history-summary">${escapeHtml(commit.full)}</p>` : ""}
                ${
                  (rev.globalInstruction || "").trim() || (commit.responses && commit.responses.length)
                    ? `
                      <div class="ll-history-extra-details">
                        ${
                          (rev.globalInstruction || "").trim()
                            ? `<div><span class="ll-history-extra-label">全局要求：</span>${escapeHtml(rev.globalInstruction.trim())}</div>`
                            : ""
                        }
                        ${
                          commit.responses && commit.responses.length
                            ? `
                              <div>
                                <span class="ll-history-extra-label">批注处理明细：</span>
                                <ul class="ll-history-extra-list">
                                  ${commit.responses.map((r) => `<li>${escapeHtml(r.explanation)}</li>`).join("")}
                                </ul>
                              </div>
                            `
                            : ""
                        }
                      </div>
                    `
                    : ""
                }
              `
              : commit.brief
                ? `<p class="ll-history-summary is-clamped">${escapeHtml(commit.brief)}</p>`
                : "";

            return `
              <article class="ll-history-item ${isCurrent ? "is-current" : ""} ${isRolledBack ? "is-rolled-back" : ""}" data-rev-id="${escapeHtml(rev.id)}">
                <div class="ll-history-top">
                  <h3 class="ll-history-title" title="${escapeHtml(commit.full || commit.title)}">${escapeHtml(commit.title)}</h3>
                  <time class="ll-history-time" datetime="${escapeHtml(rev.createdAt || "")}" title="${escapeHtml(formatTime(rev.createdAt))}">${escapeHtml(formatTimeHM(rev.createdAt))}</time>
                </div>
                <div class="ll-history-meta-row">
                  ${metaItems.join('<span class="ll-ann-meta-sep" aria-hidden="true">·</span>')}
                </div>
                ${
                  extraDetailsHtml || commit.hasExtra
                    ? `
                      <div class="ll-history-summary-block">
                        ${extraDetailsHtml}
                        ${
                          commit.hasExtra
                            ? `<button class="ll-history-expand-btn" type="button" data-toggle-summary="${escapeHtml(rev.id)}" aria-expanded="${isExpanded}">${isExpanded ? "收起完整说明" : "展开完整说明"}</button>`
                            : ""
                        }
                      </div>
                    `
                    : ""
                }
                ${
                  diffs.length
                    ? `
                      <div class="ll-history-files">
                        ${diffs
                          .map((d, dIdx) => {
                            const diffKey = `${rev.id}:${dIdx}`;
                            const isDiffOpen = historyDiffOpenState.get(diffKey) === true;
                            return `
                              <details class="ll-diff-file" data-diff-key="${escapeHtml(diffKey)}"${isDiffOpen ? " open" : ""}>
                                <summary class="ll-diff-file-summary">
                                  <span class="ll-diff-file-left">
                                    ${LUCIDE_ICONS.diffChevron}
                                    ${LUCIDE_ICONS.fileCode}
                                    <span class="ll-diff-file-name" title="${escapeHtml(d.file)}">${escapeHtml(d.file)}</span>
                                  </span>
                                  <span class="ll-diff-file-right">
                                    <span class="ll-history-stat-add">+${d.addedLines || 0}</span>
                                    <span class="ll-history-stat-del">-${d.removedLines || 0}</span>
                                    <button class="ll-diff-file-open-btn" type="button" data-open-main-diff="${escapeHtml(rev.id)}" data-diff-index="${dIdx}" title="在主区域查看完整 Diff" aria-label="在主区域查看完整 Diff">${LUCIDE_ICONS.maximize}</button>
                                  </span>
                                </summary>
                                ${renderGitHubDiffTableHtml(d.unifiedDiff)}
                              </details>
                            `;
                          })
                          .join("")}
                      </div>
                    `
                    : ""
                }
                ${
                  diffs.length || !isRolledBack
                    ? `
                      <div class="ll-history-actions">
                        ${
                          diffs.length
                            ? `<button class="ll-ann-action-btn" type="button" data-open-main-diff="${escapeHtml(rev.id)}" data-diff-index="0">${LUCIDE_ICONS.maximize}<span>查看完整 Diff</span></button>`
                            : ""
                        }
                        ${
                          !isRolledBack
                            ? `<button class="ll-ann-action-btn" type="button" data-rollback-id="${escapeHtml(rev.id)}">${LUCIDE_ICONS.rotateCcw}<span>回滚至此版本</span></button>`
                            : ""
                        }
                      </div>
                    `
                    : ""
                }
              </article>
            `;
          })
          .join("")}
      </section>
    `
    )
    .join("");

  const revById = new Map(revs.map((r) => [r.id, r]));

  historyScroll.querySelectorAll("[data-toggle-summary]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.toggleSummary;
      if (historySummaryExpandedState.has(id)) {
        historySummaryExpandedState.delete(id);
      } else {
        historySummaryExpandedState.add(id);
      }
      renderHistoryTab();
    });
  });

  historyScroll.querySelectorAll(".ll-diff-file[data-diff-key]").forEach((details) => {
    details.addEventListener("toggle", () => {
      historyDiffOpenState.set(details.dataset.diffKey, details.open);
    });
  });

  historyScroll.querySelectorAll("[data-open-main-diff]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const rev = revById.get(btn.dataset.openMainDiff);
      if (!rev) return;
      const commit = formatRevisionCommitText(rev);
      openMainDiffViewer({
        title: commit.title,
        meta: `${formatTime(rev.createdAt)} · ${(rev.diffs || []).length} 个文件`,
        summary: commit.full || "",
        diffs: rev.diffs || [],
        revisionId: rev.id,
        canRollback: !rev.rolledBack,
        activeFileIndex: Number(btn.dataset.diffIndex) || 0,
      });
    });
  });

  historyScroll.querySelectorAll("[data-rollback-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      executeRollback(btn.dataset.rollbackId, btn);
    });
  });
}

// === Toolbar Controls & Shortcuts ===
if (openVscodeBtn) {
  openVscodeBtn.addEventListener("click", async () => {
    if (!projectId) return;
    openVscodeBtn.disabled = true;
    try {
      await apiFetch("/api/project/open-vscode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: projectId, file: currentSourcePath || "" }),
      });
      showToast("正在使用 VS Code 打开 LaTeX 工程…");
    } catch (err) {
      showToast(err.message || "无法启动 VS Code", { error: true });
    } finally {
      openVscodeBtn.disabled = false;
    }
  });
}
settingsBtn.addEventListener("click", () => settingsModal.open(0));
bannerConfigTexBtn.addEventListener("click", () => settingsModal.open(1));

function capturePdfZoomAnchor(clientX = null, clientY = null) {
  const vRect = pdfViewer.getBoundingClientRect();
  const offsetX = clientX !== null ? clientX - vRect.left : vRect.width / 2;
  const offsetY = clientY !== null ? clientY - vRect.top : vRect.height / 2;
  const scrollW = Math.max(1, pdfViewer.scrollWidth);
  const scrollH = Math.max(1, pdfViewer.scrollHeight);
  return {
    offsetX,
    offsetY,
    ratioX: (pdfViewer.scrollLeft + offsetX) / scrollW,
    ratioY: (pdfViewer.scrollTop + offsetY) / scrollH,
  };
}

function restorePdfZoomAnchor(anchor) {
  if (!anchor) return;
  pdfViewer.scrollLeft = Math.max(0, anchor.ratioX * pdfViewer.scrollWidth - anchor.offsetX);
  pdfViewer.scrollTop = Math.max(0, anchor.ratioY * pdfViewer.scrollHeight - anchor.offsetY);
}

function setPdfZoomPreviewScale(scale) {
  const host = pdfViewer.querySelector(".pdf-pages");
  if (!host) return;
  host.style.transformOrigin = "top center";
  host.style.transform = Math.abs(scale - 1) < 0.001 ? "" : `scale(${scale})`;
}

function schedulePdfZoomRerender(anchor) {
  window.clearTimeout(zoomRenderTimer);
  zoomRenderTimer = window.setTimeout(() => {
    renderAllPdfPages({ keepAnchor: anchor });
  }, 140);
}

function applyPdfZoom(nextZoom, clientX = null, clientY = null) {
  if (!pdfDoc) return;
  const clamped = Math.max(0.5, Math.min(3.0, +nextZoom.toFixed(3)));
  if (Math.abs(clamped - pdfZoom) < 0.001) return;
  const anchor = capturePdfZoomAnchor(clientX, clientY);
  pdfZoom = clamped;
  pdfZoomLabel.textContent = `${Math.round(pdfZoom * 100)}%`;
  setPdfZoomPreviewScale(pdfZoom / (renderedPdfZoom || 1));
  schedulePdfZoomRerender(anchor);
}

function handlePdfWheel(event) {
  if (!(event.ctrlKey || event.metaKey) || !pdfDoc) return;
  event.preventDefault();
  selectionMenu.hidden = true;
  const factor = Math.max(0.75, Math.min(1.35, Math.exp(-event.deltaY * 0.0025)));
  applyPdfZoom(pdfZoom * factor, event.clientX, event.clientY);
}

pdfViewer.addEventListener("wheel", handlePdfWheel, { passive: false });

zoomOutBtn.addEventListener("click", () => {
  applyPdfZoom(pdfZoom / 1.18);
});
zoomInBtn.addEventListener("click", () => {
  applyPdfZoom(pdfZoom * 1.18);
});
fitWidthBtn.addEventListener("click", () => {
  applyPdfZoom(1.0);
});
pdfZoomLabel.addEventListener("click", () => {
  applyPdfZoom(1.0);
});

function updateCurrentVisiblePage() {
  const pages = Array.from(pdfViewer.querySelectorAll(".pdf-page"));
  if (!pages.length) return;
  const vRect = pdfViewer.getBoundingClientRect();
  const mid = vRect.top + vRect.height * 0.35;
  let cur = 1;
  for (const p of pages) {
    const r = p.getBoundingClientRect();
    if (r.top <= mid) cur = Number(p.dataset.pageNumber) || 1;
  }
  pageNumberInput.value = String(cur);
}

pdfViewer.addEventListener("scroll", updateCurrentVisiblePage);
pageNumberInput.addEventListener("change", () => {
  const num = Number(pageNumberInput.value);
  const el = pdfViewer.querySelector(`.pdf-page[data-page-number="${num}"]`);
  el?.scrollIntoView({ behavior: "smooth", block: "start" });
});

document.addEventListener("keydown", (e) => {
  if (e.target.matches("input, textarea, select")) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && e.target === sourceCodeEditor) {
      e.preventDefault();
      saveCurrentSource({ recompile: false });
    }
    return;
  }
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    e.preventDefault();
    runCompile();
  }
});

// Boot
loadSettingsMeta();
loadProject({ reloadPdf: true });
