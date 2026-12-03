import { apiFetch, escapeHtml, fileToBase64, formatTime, showToast } from "../lib/api.js";
import { initSettingsModal } from "../components/settings_modal.js";

const categoryMainRows = document.getElementById("categoryMainRows");
const addCategoryBtn = document.getElementById("addCategoryBtn");
const currentCategoryName = document.getElementById("currentCategoryName");
const libraryStatus = document.getElementById("libraryStatus");
const searchInput = document.getElementById("librarySearchInput");
const projectList = document.getElementById("projectList");
const projectInfoPanel = document.getElementById("projectInfoPanel");
const settingsButton = document.getElementById("settingsButton");
const refreshButton = document.getElementById("refreshProjectsButton");
const createDemoButton = document.getElementById("createDemoButton");
const importMenuButton = document.getElementById("importMenuButton");
const importMenu = document.getElementById("importMenu");
const zipFileInput = document.getElementById("zipFileInput");
const folderFileInput = document.getElementById("folderFileInput");
const localPathInput = document.getElementById("localPathInput");
const localPathImportBtn = document.getElementById("localPathImportBtn");
const libraryView = document.getElementById("libraryView");

const settingsModal = initSettingsModal();

let categories = [];
let projects = [];
let selectedCategoryId = "all";
let selectedProjectId = "";

function setStatus(text, isError = false) {
  libraryStatus.textContent = text || "";
  libraryStatus.classList.toggle("error", isError);
}

function renderCategories() {
  const counts = { all: projects.length };
  projects.forEach((p) => {
    const cid = p.category || "drafting";
    counts[cid] = (counts[cid] || 0) + 1;
  });

  categoryMainRows.innerHTML = categories
    .map((cat) => {
      const active = cat.id === selectedCategoryId;
      const count = counts[cat.id] || 0;
      return `
        <button class="category-item ${active ? "active" : ""}" type="button" data-cat-id="${escapeHtml(cat.id)}" style="width:100%;display:flex;align-items:center;justify-content:space-between;">
          <span style="display:inline-flex;align-items:center;gap:8px;min-width:0;">
            <svg class="category-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(cat.name)}</span>
          </span>
          <span style="font-size:11px;color:var(--note-tertiary);">${count}</span>
        </button>
      `;
    })
    .join("");

  categoryMainRows.querySelectorAll("[data-cat-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      selectedCategoryId = btn.dataset.catId;
      const cat = categories.find((c) => c.id === selectedCategoryId);
      currentCategoryName.textContent = cat ? cat.name : "全部工程";
      renderCategories();
      renderProjects();
    });
  });
}

function filteredProjects() {
  const q = searchInput.value.trim().toLowerCase();
  return projects.filter((p) => {
    if (selectedCategoryId !== "all" && (p.category || "drafting") !== selectedCategoryId) {
      return false;
    }
    if (!q) return true;
    return (
      (p.title || "").toLowerCase().includes(q) ||
      (p.paperTitle || "").toLowerCase().includes(q) ||
      (p.mainTex || "").toLowerCase().includes(q)
    );
  });
}

function compileBadgeHtml(p) {
  if (p.lastCompileStatus === "success") {
    const label = p.lastCompileMode === "builtin_preview" ? "已编译 (预览)" : `已编译 (${p.lastCompileMode || "TeX"})`;
    return `<span class="ll-pill ok">${escapeHtml(label)}</span>`;
  }
  if (p.lastCompileStatus === "warning") {
    return `<span class="ll-pill warn">编译有警告</span>`;
  }
  if (p.lastCompileStatus === "error") {
    return `<span class="ll-pill err">编译出错</span>`;
  }
  return `<span class="ll-pill">未编译</span>`;
}

function renderProjects() {
  const list = filteredProjects();
  if (!list.length) {
    projectList.innerHTML = `
      <div class="ll-empty-library">
        <h3>还没有 LaTeX 论文工程</h3>
        <p>导入本地 LaTeX 工程（支持 ZIP 压缩包、文件夹上传或本机路径），编译成 PDF 后即可在 PDF 页面中选中文字、撰写修改意见，并交由 AI 汇总改写与自动重编译。</p>
        <div class="ll-empty-actions">
          <button id="emptyDemoBtn" class="ll-btn primary" type="button">创建示例论文并体验</button>
          <button id="emptyImportBtn" class="ll-btn" type="button">导入本地 LaTeX 工程</button>
        </div>
      </div>
    `;
    document.getElementById("emptyDemoBtn")?.addEventListener("click", createDemoProject);
    document.getElementById("emptyImportBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      importMenu.hidden = false;
    });
    renderProjectInfo(null);
    return;
  }

  if (!list.some((p) => p.id === selectedProjectId)) {
    selectedProjectId = list[0].id;
  }

  projectList.innerHTML = `
    <div class="paper-table-wrap">
      <table class="paper-table" style="width:100%;border-collapse:collapse;">
        <thead>
          <tr>
            <th style="text-align:left;">论文工程</th>
            <th style="text-align:left;width:130px;">主文件</th>
            <th style="text-align:center;width:100px;">待改批注</th>
            <th style="text-align:center;width:130px;">编译状态</th>
            <th style="text-align:right;width:138px;">更新时间</th>
            <th style="text-align:right;width:96px;">操作</th>
          </tr>
        </thead>
        <tbody>
          ${list
            .map((p) => {
              const selected = p.id === selectedProjectId;
              return `
                <tr class="paper-table-row ${selected ? "is-selected" : ""}" data-pid="${escapeHtml(p.id)}" tabindex="0" style="cursor:pointer;">
                  <td>
                    <a class="paper-title-button" href="./workspace.html?id=${encodeURIComponent(p.id)}" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">
                      <svg class="paper-title-type-icon paper-type-icon" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M8 13h8"/><path d="M8 17h5"/></svg>
                      <span class="paper-title-text">${escapeHtml(p.paperTitle || p.title)}</span>
                    </a>
                  </td>
                  <td style="font-family:var(--note-mono);font-size:11.5px;color:var(--note-secondary);">${escapeHtml(p.mainTex || "—")}</td>
                  <td style="text-align:center;">
                    ${p.pendingAnnotationCount > 0 ? `<span class="ll-pill accent">${p.pendingAnnotationCount} 条待改</span>` : `<span style="color:var(--note-tertiary);font-size:11.5px;">${p.annotationCount || 0} 条</span>`}
                  </td>
                  <td style="text-align:center;">${compileBadgeHtml(p)}</td>
                  <td class="paper-date-cell" style="text-align:right;">${escapeHtml(formatTime(p.updatedAt))}</td>
                  <td style="text-align:right;">
                    <a class="ll-btn sm" href="./workspace.html?id=${encodeURIComponent(p.id)}" style="text-decoration:none;">写作台</a>
                  </td>
                </tr>
              `;
            })
            .join("")}
        </tbody>
      </table>
    </div>
  `;

  projectList.querySelectorAll("tr[data-pid]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest("a")) return;
      selectedProjectId = row.dataset.pid;
      renderProjects();
    });
    row.addEventListener("dblclick", (e) => {
      if (e.target.closest("a")) return;
      window.location.href = `./workspace.html?id=${encodeURIComponent(row.dataset.pid)}`;
    });
  });

  const activeProj = list.find((p) => p.id === selectedProjectId) || list[0];
  renderProjectInfo(activeProj);
}

function renderProjectInfo(project) {
  if (!project) {
    projectInfoPanel.innerHTML = `<div class="ll-empty-hint"><strong>工程详情</strong>选择一个 LaTeX 工程查看其编译状态、批注进度与快捷操作。</div>`;
    return;
  }
  const catName = (categories.find((c) => c.id === project.category) || {}).name || "撰写中";
  projectInfoPanel.innerHTML = `
    <div class="ll-project-info-card">
      <div>
        <h3 class="ll-info-title">${escapeHtml(project.title)}</h3>
        ${project.paperTitle && project.paperTitle !== project.title ? `<p class="ll-info-subtitle">${escapeHtml(project.paperTitle)}</p>` : ""}
      </div>
      <div class="ll-info-actions">
        <a class="ll-btn primary" href="./workspace.html?id=${encodeURIComponent(project.id)}" style="text-decoration:none;width:100%;">
          打开 LaTeX 写作台 →
        </a>
        <div class="ll-info-actions-row">
          <button id="infoCompileBtn" class="ll-btn sm" type="button">重新编译</button>
          <a class="ll-btn sm" href="/api/project/export-zip?id=${encodeURIComponent(project.id)}" style="text-decoration:none;">导出 ZIP</a>
        </div>
        ${project.sourceLocalPath ? `<button id="infoSyncBackBtn" class="ll-btn sm" type="button">同步源码回本地目录</button>` : ""}
      </div>
      <dl class="ll-info-meta">
        <div class="ll-info-meta-row"><dt>分类</dt><dd>${escapeHtml(catName)}</dd></div>
        <div class="ll-info-meta-row"><dt>主文件</dt><dd style="font-family:var(--note-mono);">${escapeHtml(project.mainTex || "未检测")}</dd></div>
        <div class="ll-info-meta-row"><dt>编译状态</dt><dd>${compileBadgeHtml(project)}</dd></div>
        <div class="ll-info-meta-row"><dt>待处理批注</dt><dd>${project.pendingAnnotationCount || 0} / ${project.annotationCount || 0} 条</dd></div>
        <div class="ll-info-meta-row"><dt>AI 修改轮次</dt><dd>${project.revisionCount || 0} 次</dd></div>
        <div class="ll-info-meta-row"><dt>最近编译</dt><dd>${escapeHtml(formatTime(project.lastCompiledAt))}</dd></div>
        ${project.sourceLocalPath ? `<div class="ll-info-meta-row"><dt>关联本地路径</dt><dd style="font-family:var(--note-mono);font-size:11px;">${escapeHtml(project.sourceLocalPath)}</dd></div>` : ""}
      </dl>
      <div style="margin-top:auto;padding-top:12px;">
        <button id="infoDeleteBtn" class="ll-btn sm danger" type="button" style="width:100%;">删除工程</button>
      </div>
    </div>
  `;

  document.getElementById("infoCompileBtn")?.addEventListener("click", async () => {
    setStatus(`正在编译 ${project.title}…`);
    try {
      await apiFetch("/api/project/compile", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: project.id }),
      });
      showToast("编译完成");
      await loadProjects();
    } catch (err) {
      showToast(err.message, { error: true });
    } finally {
      setStatus("");
    }
  });

  document.getElementById("infoSyncBackBtn")?.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/project/sync-local", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: project.id }),
      });
      showToast(`已将 ${res.syncedFiles} 个源码文件回写至 ${res.targetDir}`);
    } catch (err) {
      showToast(err.message, { error: true });
    }
  });

  document.getElementById("infoDeleteBtn")?.addEventListener("click", async () => {
    if (!window.confirm(`确定删除工程「${project.title}」吗？（不会删除您原有的本地目录文件）`)) return;
    try {
      await apiFetch("/api/project/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: project.id }),
      });
      showToast("已删除工程");
      await loadProjects();
    } catch (err) {
      showToast(err.message, { error: true });
    }
  });
}

async function loadProjects() {
  try {
    const data = await apiFetch("/api/projects");
    categories = data.categories || [];
    projects = data.projects || [];
    renderCategories();
    renderProjects();
  } catch (err) {
    setStatus(`加载失败：${err.message}`, true);
  }
}

async function createDemoProject() {
  createDemoButton.disabled = true;
  setStatus("正在创建示例 LaTeX 论文并编译 PDF…");
  try {
    const res = await apiFetch("/api/projects/create-demo", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category: selectedCategoryId === "all" ? "drafting" : selectedCategoryId }),
    });
    showToast("示例论文已创建并编译完成");
    window.location.href = `./workspace.html?id=${encodeURIComponent(res.project.id)}`;
  } catch (err) {
    showToast(err.message, { error: true });
    setStatus(err.message, true);
  } finally {
    createDemoButton.disabled = false;
  }
}

async function importZipFile(file) {
  if (!file) return;
  importMenu.hidden = true;
  setStatus(`正在导入并编译 ${file.name}…`);
  try {
    const zipBase64 = await fileToBase64(file);
    const res = await apiFetch("/api/projects/import-zip", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        filename: file.name,
        zipBase64,
        category: selectedCategoryId === "all" ? "drafting" : selectedCategoryId,
        autoCompile: true,
      }),
    });
    showToast(`已导入工程：${res.project.title}`);
    selectedProjectId = res.project.id;
    await loadProjects();
  } catch (err) {
    showToast(err.message, { error: true });
    setStatus(err.message, true);
  } finally {
    setStatus("");
    zipFileInput.value = "";
  }
}

async function importFolderFiles(fileList) {
  const arr = Array.from(fileList || []);
  if (!arr.length) return;
  importMenu.hidden = true;
  setStatus(`正在读取并导入 ${arr.length} 个文件…`);
  try {
    const files = [];
    for (const f of arr) {
      if (f.size > 25 * 1024 * 1024) continue;
      files.push({
        path: f.webkitRelativePath || f.name,
        contentBase64: await fileToBase64(f),
      });
    }
    const res = await apiFetch("/api/projects/import-files", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        files,
        category: selectedCategoryId === "all" ? "drafting" : selectedCategoryId,
        autoCompile: true,
      }),
    });
    showToast(`已导入文件夹工程：${res.project.title}`);
    selectedProjectId = res.project.id;
    await loadProjects();
  } catch (err) {
    showToast(err.message, { error: true });
    setStatus(err.message, true);
  } finally {
    setStatus("");
    folderFileInput.value = "";
  }
}

async function importLocalPath() {
  const dir = localPathInput.value.trim();
  if (!dir) {
    showToast("请输入本地 LaTeX 工程文件夹路径", { error: true });
    return;
  }
  importMenu.hidden = true;
  setStatus(`正在从 ${dir} 导入并编译…`);
  try {
    const res = await apiFetch("/api/projects/import-local", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        localDir: dir,
        category: selectedCategoryId === "all" ? "drafting" : selectedCategoryId,
        autoCompile: true,
      }),
    });
    localPathInput.value = "";
    showToast(`已导入工程：${res.project.title}`);
    selectedProjectId = res.project.id;
    await loadProjects();
  } catch (err) {
    showToast(err.message, { error: true });
    setStatus(err.message, true);
  } finally {
    setStatus("");
  }
}

// Event bindings
settingsButton.addEventListener("click", () => settingsModal.open(0));
refreshButton.addEventListener("click", loadProjects);
createDemoButton.addEventListener("click", createDemoProject);
searchInput.addEventListener("input", renderProjects);

importMenuButton.addEventListener("click", (e) => {
  e.stopPropagation();
  importMenu.hidden = !importMenu.hidden;
  importMenuButton.setAttribute("aria-expanded", String(!importMenu.hidden));
});
document.addEventListener("click", (e) => {
  if (!importMenu.hidden && !importMenu.contains(e.target) && e.target !== importMenuButton) {
    importMenu.hidden = true;
    importMenuButton.setAttribute("aria-expanded", "false");
  }
});

zipFileInput.addEventListener("change", () => importZipFile(zipFileInput.files[0]));
folderFileInput.addEventListener("change", () => importFolderFiles(folderFileInput.files));
localPathImportBtn.addEventListener("click", importLocalPath);
localPathInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    importLocalPath();
  }
});

addCategoryBtn.addEventListener("click", async () => {
  const name = window.prompt("输入新分类名称（如：ICRA 2026、IEEE T-RO）：");
  if (!name || !name.trim()) return;
  try {
    await apiFetch("/api/categories", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: name.trim() }),
    });
    await loadProjects();
  } catch (err) {
    showToast(err.message, { error: true });
  }
});

// Drag & Drop ZIP onto library window
libraryView.addEventListener("dragover", (e) => {
  e.preventDefault();
  libraryView.classList.add("library-file-drag-over");
});
libraryView.addEventListener("dragleave", () => {
  libraryView.classList.remove("library-file-drag-over");
});
libraryView.addEventListener("drop", (e) => {
  e.preventDefault();
  libraryView.classList.remove("library-file-drag-over");
  const file = e.dataTransfer?.files?.[0];
  if (file && file.name.toLowerCase().endsWith(".zip")) {
    importZipFile(file);
  } else if (file) {
    showToast("请拖入包含 LaTeX 源码的 .zip 压缩包，或通过「导入」菜单选择文件夹", { error: true });
  }
});

loadProjects();
