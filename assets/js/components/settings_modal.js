// Shared Settings Modal (reusing Paper Lantern's #cloudConfigOverlay / #cloudConfigForm visual design).
import { apiFetch, escapeHtml, showToast } from "../lib/api.js";

const SETTINGS_HTML = `
  <div id="cloudConfigOverlay" class="cloud-config-overlay" hidden>
    <form id="cloudConfigForm" class="cloud-config-card" role="dialog" aria-modal="true" aria-labelledby="settingsTitle" tabindex="-1">
      <header class="cloud-config-header">
        <h2 id="settingsTitle">设置</h2>
        <button id="cloudConfigCloseButton" class="drawer-close-button" type="button" aria-label="关闭设置"></button>
      </header>
      <div class="settings-split">
        <nav class="settings-nav" role="tablist" aria-label="设置分组" aria-orientation="vertical">
          <button id="settingsNavAi" class="settings-nav-item is-active" type="button" role="tab" aria-selected="true" aria-controls="settingsPageAi">
            <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="4.5" y="4.5" width="11" height="11" rx="2"/><path d="M8 1.5v3m4-3v3m-4 11v3m4-3v3M1.5 8h3m-3 4h3m11-4h3m-3 4h3"/><path d="M8 8h4v4H8z"/></svg>
            <span>AI 接口</span>
          </button>
          <button id="settingsNavLatex" class="settings-nav-item" type="button" role="tab" aria-selected="false" aria-controls="settingsPageLatex">
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 4h12v12H4z"/><path d="M7 8h6M7 12h4"/></svg>
            <span>编译引擎</span>
          </button>
          <button id="settingsNavModules" class="settings-nav-item" type="button" role="tab" aria-selected="false" aria-controls="settingsPageModules">
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 5h12M4 10h12M4 15h12"/><circle cx="7" cy="5" r="2"/><circle cx="13" cy="10" r="2"/><circle cx="8" cy="15" r="2"/></svg>
            <span>写作提示词</span>
          </button>
        </nav>
        <div class="settings-content">
          <section id="settingsPageAi" class="settings-page" role="tabpanel" aria-labelledby="settingsNavAi">
            <div class="settings-page-heading">
              <h3>AI 接口</h3>
              <p>配置 OpenAI 兼容的论文改写与编译纠错模型接口，密钥使用 Windows DPAPI 本地加密保存。</p>
            </div>
            <div id="importPaperLanternBanner" class="ll-import-pl-banner" hidden>
              <span>检测到本机 Paper Lantern 已配置 AI 接口，可一键复用其接口与密钥。</span>
              <button id="importPaperLanternBtn" class="ll-btn sm accent" type="button">一键导入配置</button>
            </div>
            <div class="settings-profile-toolbar">
              <div class="settings-field">
                <label for="aiProfileSelect">当前接口配置</label>
                <select id="aiProfileSelect"></select>
              </div>
              <button id="aiProfileAddButton" class="settings-button" type="button">新建</button>
              <button id="aiProfileDeleteButton" class="settings-button" type="button">删除</button>
            </div>
            <section class="settings-group">
              <h4>连接参数</h4>
              <div class="settings-fields">
                <div class="settings-field">
                  <label for="aiProfileNameInput">配置名称</label>
                  <input id="aiProfileNameInput" type="text" placeholder="例如：论文精修模型" />
                </div>
                <div class="settings-field">
                  <label for="aiBaseUrlInput">接口地址 (Base URL)</label>
                  <input id="aiBaseUrlInput" type="url" placeholder="https://api.openai.com/v1" spellcheck="false" />
                </div>
                <div class="settings-field">
                  <label for="aiModelInput">模型 ID</label>
                  <div class="settings-model-control" style="display:flex;gap:8px;">
                    <input id="aiModelInput" type="text" placeholder="gpt-4o / deepseek-chat / claude-3-5-sonnet" spellcheck="false" style="flex:1;" />
                    <button id="aiModelsLoadButton" class="settings-button" type="button">加载模型</button>
                  </div>
                  <select id="aiModelSelect" hidden style="margin-top:6px;"></select>
                  <p id="aiModelsStatus" class="settings-hint">可直接填写模型 ID，或点击「加载模型」从接口读取列表。</p>
                </div>
                <div class="settings-field">
                  <label for="aiApiKeyInput">API 密钥</label>
                  <div class="settings-secret-wrap" style="position:relative;">
                    <input id="aiApiKeyInput" type="password" autocomplete="new-password" placeholder="留空以保留现有密钥" />
                  </div>
                  <p id="aiApiKeyHint" class="settings-hint">已保存密钥仅展示尾号。</p>
                </div>
              </div>
              <div class="ai-api-test-row" style="margin-top:16px;display:flex;align-items:center;gap:12px;">
                <button id="aiApiTestButton" class="ll-btn" type="button">测试连接</button>
                <span id="aiApiTestStatus" class="settings-hint"></span>
              </div>
            </section>
          </section>

          <section id="settingsPageLatex" class="settings-page" role="tabpanel" aria-labelledby="settingsNavLatex" hidden>
            <div class="settings-page-heading">
              <h3>LaTeX 编译引擎</h3>
              <p>支持自动调用本地 TeX Live / MiKTeX / Tectonic（含 SyncTeX 双向定位）；未安装本地 TeX 时自动启用内置 PyMuPDF 学术预览模式。</p>
            </div>
            <section class="settings-group">
              <h4>编译器设置</h4>
              <div class="settings-fields">
                <div class="settings-field">
                  <label for="latexCompilerSelect">默认编译引擎</label>
                  <select id="latexCompilerSelect">
                    <option value="auto">自动选择（优先本地 XeLaTeX/pdfLaTeX，无本地 TeX 时用内置预览）</option>
                    <option value="xelatex">XeLaTeX（推荐中英文论文）</option>
                    <option value="pdflatex">pdfLaTeX（经典英文期刊模板）</option>
                    <option value="lualatex">LuaLaTeX</option>
                    <option value="latexmk">latexmk（自动多轮与参考文献编译）</option>
                    <option value="tectonic">Tectonic（自动按需下载宏包）</option>
                    <option value="builtin_preview">内置快速预览（PyMuPDF，无需安装 TeX）</option>
                  </select>
                </div>
                <div class="settings-field">
                  <label for="latexBinDirInput">自定义 TeX bin 目录（可选）</label>
                  <div style="display:flex;gap:8px;">
                    <input id="latexBinDirInput" type="text" placeholder="例如：C:\\texlive\\2025\\bin\\windows 或 D:\\MiKTeX\\miktex\\bin\\x64" spellcheck="false" style="flex:1;" />
                    <button id="latexRescanButton" class="ll-btn" type="button">检测引擎</button>
                  </div>
                  <div id="latexEngineStatus" class="ll-engine-grid"></div>
                </div>
                <div class="settings-field">
                  <label style="display:flex;align-items:center;gap:8px;cursor:pointer;color:var(--note-ink);">
                    <input id="latexAutoCompileCheck" type="checkbox" style="width:auto;height:auto;min-height:auto;" />
                    <span>AI 应用批注修改后自动重新编译 PDF</span>
                  </label>
                </div>
                <div class="settings-field">
                  <label style="display:flex;align-items:center;gap:8px;cursor:pointer;color:var(--note-ink);">
                    <input id="latexSendImageCheck" type="checkbox" style="width:auto;height:auto;min-height:auto;" />
                    <span>向支持视觉的多模态 AI 一并发送 PDF 批注区域截图，辅助理解所选内容</span>
                  </label>
                </div>
              </div>
            </section>
          </section>

          <section id="settingsPageModules" class="settings-page" role="tabpanel" aria-labelledby="settingsNavModules" hidden>
            <div class="settings-page-heading">
              <h3>写作提示词</h3>
              <p>为批注改写、编译纠错与学术润色指定额外要求（如目标期刊风格、英式/美式拼写、篇幅偏好等）。</p>
            </div>
            <div id="settingsModuleList" class="settings-fields"></div>
          </section>
        </div>
      </div>
      <footer class="settings-footer" style="display:flex;align-items:center;justify-content:space-between;padding:12px 24px;border-top:1px solid var(--settings-line);">
        <p id="settingsSaveStatus" style="margin:0;font-size:12px;color:var(--settings-secondary);">修改后点击保存即可生效</p>
        <div style="display:flex;gap:8px;">
          <button id="settingsCancelButton" class="ll-btn" type="button">关闭</button>
          <button id="settingsSaveButton" class="ll-btn primary" type="submit">保存设置</button>
        </div>
      </footer>
    </form>
  </div>
`;

export function initSettingsModal(options = {}) {
  if (!document.getElementById("cloudConfigOverlay")) {
    document.body.insertAdjacentHTML("beforeend", SETTINGS_HTML);
  }
  const overlay = document.getElementById("cloudConfigOverlay");
  const form = document.getElementById("cloudConfigForm");
  const closeBtn = document.getElementById("cloudConfigCloseButton");
  const cancelBtn = document.getElementById("settingsCancelButton");
  const saveStatus = document.getElementById("settingsSaveStatus");

  const navButtons = [
    [document.getElementById("settingsNavAi"), document.getElementById("settingsPageAi")],
    [document.getElementById("settingsNavLatex"), document.getElementById("settingsPageLatex")],
    [document.getElementById("settingsNavModules"), document.getElementById("settingsPageModules")],
  ];

  const importBanner = document.getElementById("importPaperLanternBanner");
  const importBtn = document.getElementById("importPaperLanternBtn");
  const profileSelect = document.getElementById("aiProfileSelect");
  const profileAddBtn = document.getElementById("aiProfileAddButton");
  const profileDelBtn = document.getElementById("aiProfileDeleteButton");
  const nameInput = document.getElementById("aiProfileNameInput");
  const baseUrlInput = document.getElementById("aiBaseUrlInput");
  const modelInput = document.getElementById("aiModelInput");
  const modelSelect = document.getElementById("aiModelSelect");
  const loadModelsBtn = document.getElementById("aiModelsLoadButton");
  const modelsStatus = document.getElementById("aiModelsStatus");
  const apiKeyInput = document.getElementById("aiApiKeyInput");
  const apiKeyHint = document.getElementById("aiApiKeyHint");
  const testBtn = document.getElementById("aiApiTestButton");
  const testStatus = document.getElementById("aiApiTestStatus");

  const compilerSelect = document.getElementById("latexCompilerSelect");
  const binDirInput = document.getElementById("latexBinDirInput");
  const rescanBtn = document.getElementById("latexRescanButton");
  const engineStatus = document.getElementById("latexEngineStatus");
  const autoCompileCheck = document.getElementById("latexAutoCompileCheck");
  const sendImageCheck = document.getElementById("latexSendImageCheck");
  const moduleList = document.getElementById("settingsModuleList");

  let state = {
    profiles: [],
    activeProfileId: "",
    modules: {},
    moduleDefinitions: [],
    latex: {},
  };

  function switchTab(index) {
    navButtons.forEach(([btn, page], i) => {
      const active = i === index;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
      page.hidden = !active;
    });
  }
  navButtons.forEach(([btn], i) => btn.addEventListener("click", () => switchTab(i)));

  function currentProfile() {
    return state.profiles.find((p) => p.id === state.activeProfileId) || state.profiles[0];
  }

  function syncDraftFromInputs() {
    const prof = currentProfile();
    if (!prof) return;
    prof.name = nameInput.value.trim() || "默认配置";
    prof.baseUrl = baseUrlInput.value.trim();
    prof.model = modelInput.value.trim();
    if (apiKeyInput.value.trim()) {
      prof.pendingApiKey = apiKeyInput.value.trim();
    }
  }

  function renderProfiles() {
    profileSelect.innerHTML = state.profiles
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name || p.model || p.id)}</option>`)
      .join("");
    profileSelect.value = state.activeProfileId;
    const prof = currentProfile();
    if (!prof) return;
    nameInput.value = prof.name || "";
    baseUrlInput.value = prof.baseUrl || "";
    modelInput.value = prof.model || "";
    apiKeyInput.value = prof.pendingApiKey || "";
    apiKeyHint.textContent = prof.hasApiKey
      ? `已保存密钥（尾号 ****${prof.apiKeyTail || ""}），留空则保留不变。`
      : "尚未保存密钥，请输入您的 API Key。";
    profileDelBtn.disabled = state.profiles.length <= 1;
  }

  function renderEngines(info) {
    const engines = (info && info.engines) || {};
    const names = ["xelatex", "pdflatex", "lualatex", "latexmk", "tectonic", "bibtex"];
    engineStatus.innerHTML = names
      .map((name) => {
        const ok = Boolean(engines[name]);
        return `<span class="ll-pill ${ok ? "ok" : ""}" title="${escapeHtml(engines[name] || "未检测到")}">${escapeHtml(name)} ${ok ? "✓" : "—"}</span>`;
      })
      .join("");
    if (!info?.hasLocalTex) {
      engineStatus.insertAdjacentHTML(
        "beforeend",
        `<span class="ll-pill warn">未检测到本地 TeX，将自动使用内置 PyMuPDF 预览</span>`
      );
    }
  }

  function renderModules() {
    moduleList.innerHTML = state.moduleDefinitions
      .map((def) => {
        const mod = state.modules[def.id] || { profileId: "", thinkMode: false, customPrompt: "" };
        return `
          <div class="settings-group" data-module-id="${escapeHtml(def.id)}" style="padding:12px;border:1px solid var(--note-line);border-radius:8px;background:#fff;">
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">
              <div>
                <strong style="font-size:13px;">${escapeHtml(def.name)}</strong>
                <p class="settings-hint" style="margin:2px 0 0;">${escapeHtml(def.description)}</p>
              </div>
              <label style="display:inline-flex;align-items:center;gap:5px;font-size:12px;cursor:pointer;">
                <input type="checkbox" class="mod-think" ${mod.thinkMode ? "checked" : ""} style="width:auto;height:auto;min-height:auto;" />
                Think
              </label>
            </div>
            <textarea class="mod-prompt" rows="2" placeholder="可选：输入针对「${escapeHtml(def.name)}」的个性化提示词…" style="height:auto;min-height:58px;padding:8px 10px;">${escapeHtml(mod.customPrompt || "")}</textarea>
          </div>
        `;
      })
      .join("");
  }

  function hydrate(data) {
    state.profiles = (data.ai?.profiles || []).map((p) => ({ ...p }));
    state.activeProfileId = data.ai?.activeProfileId || state.profiles[0]?.id || "";
    state.modules = data.ai?.modules || {};
    state.moduleDefinitions = data.ai?.moduleDefinitions || [];
    state.latex = data.latex || {};

    importBanner.hidden = !data.hasPaperLanternConfig;
    renderProfiles();
    compilerSelect.value = state.latex.compiler || "auto";
    binDirInput.value = state.latex.texBinDir || "";
    autoCompileCheck.checked = state.latex.autoCompileAfterAi !== false;
    sendImageCheck.checked = Boolean(state.latex.sendRegionImage);
    renderEngines(data.latexEngines);
    renderModules();
  }

  profileSelect.addEventListener("change", () => {
    syncDraftFromInputs();
    state.activeProfileId = profileSelect.value;
    renderProfiles();
  });

  profileAddBtn.addEventListener("click", () => {
    syncDraftFromInputs();
    const id = `prof-${Date.now().toString(36)}`;
    state.profiles.push({
      id,
      name: `配置 ${state.profiles.length + 1}`,
      baseUrl: "https://api.openai.com/v1",
      model: "gpt-4o",
      thinkMode: false,
      hasApiKey: false,
      apiKeyTail: "",
    });
    state.activeProfileId = id;
    renderProfiles();
  });

  profileDelBtn.addEventListener("click", () => {
    if (state.profiles.length <= 1) return;
    state.profiles = state.profiles.filter((p) => p.id !== state.activeProfileId);
    state.activeProfileId = state.profiles[0].id;
    renderProfiles();
  });

  importBtn.addEventListener("click", async () => {
    importBtn.disabled = true;
    try {
      const data = await apiFetch("/api/settings/import-paper-lantern", { method: "POST" });
      hydrate(data);
      showToast("已从 Paper Lantern 导入 AI 配置");
      options.onSaved?.(data);
    } catch (err) {
      showToast(err.message, { error: true });
    } finally {
      importBtn.disabled = false;
    }
  });

  loadModelsBtn.addEventListener("click", async () => {
    syncDraftFromInputs();
    const prof = currentProfile();
    loadModelsBtn.disabled = true;
    modelsStatus.textContent = "正在加载模型列表…";
    try {
      const data = await apiFetch("/api/settings/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ai: { id: prof.id, baseUrl: prof.baseUrl, apiKey: apiKeyInput.value.trim() } }),
      });
      const models = data.models || [];
      if (models.length) {
        modelSelect.innerHTML = `<option value="">从列表选择模型…</option>` + models.map((m) => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`).join("");
        modelSelect.hidden = false;
        modelsStatus.textContent = `已加载 ${models.length} 个模型。`;
      } else {
        modelsStatus.textContent = "接口未返回模型列表，请手动填写。";
      }
    } catch (err) {
      modelsStatus.textContent = err.message;
    } finally {
      loadModelsBtn.disabled = false;
    }
  });

  modelSelect.addEventListener("change", () => {
    if (modelSelect.value) {
      modelInput.value = modelSelect.value;
    }
  });

  testBtn.addEventListener("click", async () => {
    syncDraftFromInputs();
    const prof = currentProfile();
    testBtn.disabled = true;
    testStatus.textContent = "正在测试连接…";
    try {
      const res = await apiFetch("/api/settings/test-ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ai: {
            id: prof.id,
            baseUrl: prof.baseUrl,
            model: prof.model,
            apiKey: apiKeyInput.value.trim(),
          },
        }),
      });
      testStatus.textContent = `连接成功 (${res.model})：${res.message || "OK"}`;
      testStatus.style.color = "#247851";
    } catch (err) {
      testStatus.textContent = `连接失败：${err.message}`;
      testStatus.style.color = "#ad4540";
    } finally {
      testBtn.disabled = false;
    }
  });

  rescanBtn.addEventListener("click", async () => {
    rescanBtn.disabled = true;
    try {
      const q = encodeURIComponent(binDirInput.value.trim());
      const info = await apiFetch(`/api/latex/engines?texBinDir=${q}`);
      renderEngines(info);
      showToast(info.hasLocalTex ? "已检测到本地 TeX 编译引擎" : "未在指定路径检测到本地 TeX，将使用内置预览");
    } catch (err) {
      showToast(err.message, { error: true });
    } finally {
      rescanBtn.disabled = false;
    }
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    syncDraftFromInputs();
    const modulesPayload = {};
    moduleList.querySelectorAll("[data-module-id]").forEach((el) => {
      const id = el.dataset.moduleId;
      modulesPayload[id] = {
        thinkMode: el.querySelector(".mod-think").checked,
        customPrompt: el.querySelector(".mod-prompt").value,
      };
    });
    const payload = {
      ai: {
        activeProfileId: state.activeProfileId,
        profiles: state.profiles.map((p) => ({
          id: p.id,
          name: p.name,
          baseUrl: p.baseUrl,
          model: p.model,
          thinkMode: Boolean(p.thinkMode),
          ...(p.pendingApiKey ? { apiKey: p.pendingApiKey } : {}),
        })),
        modules: modulesPayload,
      },
      latex: {
        compiler: compilerSelect.value,
        texBinDir: binDirInput.value.trim(),
        autoCompileAfterAi: autoCompileCheck.checked,
        sendRegionImage: sendImageCheck.checked,
      },
    };
    saveStatus.textContent = "正在保存…";
    try {
      const saved = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      hydrate(saved);
      saveStatus.textContent = "已保存";
      showToast("设置已保存");
      options.onSaved?.(saved);
      close();
    } catch (err) {
      saveStatus.textContent = err.message;
      showToast(err.message, { error: true });
    }
  });

  function close() {
    overlay.hidden = true;
  }

  closeBtn.addEventListener("click", close);
  cancelBtn.addEventListener("click", close);
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) close();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !overlay.hidden) close();
  });

  async function open(tabIndex = 0) {
    overlay.hidden = false;
    switchTab(tabIndex);
    testStatus.textContent = "";
    modelSelect.hidden = true;
    try {
      const data = await apiFetch("/api/settings");
      hydrate(data);
    } catch (err) {
      showToast(err.message, { error: true });
    }
  }

  return { open, close };
}
