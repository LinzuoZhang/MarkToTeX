// Shared API, formatting, toast, and diff rendering helpers for MarkToTeX.

let toastTimer = null;

export async function apiFetch(path, options = {}) {
  const response = await fetch(path, options);
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { raw: text };
  }
  if (!response.ok) {
    const msg = (data && data.error) || `请求失败 (${response.status})`;
    throw new Error(msg);
  }
  return data;
}

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function formatTime(isoStr) {
  if (!isoStr) return "—";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}/${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function showToast(message, { error = false, duration = 2800 } = {}) {
  let node = document.getElementById("llToast");
  if (!node) {
    node = document.createElement("div");
    node.id = "llToast";
    node.className = "ll-toast";
    node.setAttribute("role", "status");
    document.body.appendChild(node);
  }
  node.textContent = message;
  node.classList.toggle("error", Boolean(error));
  node.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    node.classList.remove("visible");
  }, duration);
}

export function renderUnifiedDiffHtml(unifiedDiff) {
  const lines = String(unifiedDiff || "").split(/\r?\n/);
  return lines
    .map((line) => {
      let cls = "";
      if (line.startsWith("+") && !line.startsWith("+++")) cls = "add";
      else if (line.startsWith("-") && !line.startsWith("---")) cls = "del";
      else if (line.startsWith("@@")) cls = "hunk";
      return `<div class="ll-diff-line ${cls}">${escapeHtml(line)}</div>`;
    })
    .join("");
}

export function getFirstDiffLineNumber(unifiedDiff) {
  const match = String(unifiedDiff || "").match(/^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/m);
  return match ? Number(match[1]) || 1 : 1;
}

export function renderGitHubDiffTableHtml(unifiedDiff) {
  const rawLines = String(unifiedDiff || "").split(/\r?\n/);
  if (rawLines.length && rawLines[rawLines.length - 1] === "") {
    rawLines.pop();
  }
  const rows = [];
  let inHunk = false;
  let oldLine = 0;
  let newLine = 0;

  for (const line of rawLines) {
    if (!inHunk) {
      if (
        line.startsWith("--- ") ||
        line.startsWith("+++ ") ||
        line.startsWith("diff --git ") ||
        line.startsWith("index ")
      ) {
        continue;
      }
    }
    if (line.startsWith("@@")) {
      const m = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
      if (m) {
        oldLine = Number(m[1]);
        newLine = Number(m[2]);
        inHunk = true;
      }
      rows.push(
        `<tr class="ll-udiff-row is-hunk"><td class="ll-udiff-num">···</td><td class="ll-udiff-num">···</td><td class="ll-udiff-code" colspan="2">${escapeHtml(line)}</td></tr>`
      );
      continue;
    }
    if (!inHunk && line === "") {
      continue;
    }
    if (line.startsWith("+")) {
      const num = newLine ? String(newLine++) : "";
      rows.push(
        `<tr class="ll-udiff-row is-add"><td class="ll-udiff-num"></td><td class="ll-udiff-num">${num}</td><td class="ll-udiff-sign">+</td><td class="ll-udiff-code">${escapeHtml(line.slice(1))}</td></tr>`
      );
    } else if (line.startsWith("-")) {
      const num = oldLine ? String(oldLine++) : "";
      rows.push(
        `<tr class="ll-udiff-row is-del"><td class="ll-udiff-num">${num}</td><td class="ll-udiff-num"></td><td class="ll-udiff-sign">-</td><td class="ll-udiff-code">${escapeHtml(line.slice(1))}</td></tr>`
      );
    } else if (line.startsWith("\\")) {
      rows.push(
        `<tr class="ll-udiff-row is-meta"><td class="ll-udiff-num"></td><td class="ll-udiff-num"></td><td class="ll-udiff-sign"></td><td class="ll-udiff-code">${escapeHtml(line)}</td></tr>`
      );
    } else {
      const oNum = oldLine ? String(oldLine++) : "";
      const nNum = newLine ? String(newLine++) : "";
      const text = line.startsWith(" ") ? line.slice(1) : line;
      rows.push(
        `<tr class="ll-udiff-row is-ctx"><td class="ll-udiff-num">${oNum}</td><td class="ll-udiff-num">${nNum}</td><td class="ll-udiff-sign"> </td><td class="ll-udiff-code">${escapeHtml(text)}</td></tr>`
      );
    }
  }

  if (!rows.length) {
    return `<div class="ll-udiff-empty">无文本差异</div>`;
  }
  return `<div class="ll-udiff-wrap"><table class="ll-udiff-table"><tbody>${rows.join("")}</tbody></table></div>`;
}

export function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const idx = result.indexOf(",");
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error("读取文件失败"));
    reader.readAsDataURL(file);
  });
}
