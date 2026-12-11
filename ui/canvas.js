import { PREVIEW_ORIGIN, apiHeaders } from "./constants.js";

let canvasCurrentCode = "";
let canvasCurrentLang = "html";
let canvasCurrentFilePath = "";

const CANVAS_CONSOLE_HOOK =
  `<script>(function(){` +
  `function sendLog(lvl,msg){try{window.parent.postMessage({__kasperCanvasLog:true,level:lvl,text:String(msg)},"*");}catch(e){}}` +
  `window.addEventListener("error",function(e){sendLog("error",(e.message||"Script Error")+(e.lineno?" (строка "+e.lineno+")":""));});` +
  `window.addEventListener("unhandledrejection",function(e){sendLog("error","Promise: "+(e.reason&&e.reason.message?e.reason.message:e.reason));});` +
  `var origErr=console.error;console.error=function(){sendLog("error",Array.from(arguments).join(" "));if(origErr)origErr.apply(console,arguments);};` +
  `})();<\/script>`;

function injectCanvasHook(rawHtml) {
  if (/<head\b[^>]*>/i.test(rawHtml)) {
    return rawHtml.replace(/<head\b[^>]*>/i, (m) => m + CANVAS_CONSOLE_HOOK);
  }
  if (/<html\b[^>]*>/i.test(rawHtml)) {
    return rawHtml.replace(/<html\b[^>]*>/i, (m) => m + CANVAS_CONSOLE_HOOK);
  }
  if (/<!doctype\b[^>]*>/i.test(rawHtml)) {
    return rawHtml.replace(/<!doctype\b[^>]*>/i, (m) => m + CANVAS_CONSOLE_HOOK);
  }
  return CANVAS_CONSOLE_HOOK + rawHtml;
}

export function resetCanvasConsole() {
  const box = document.getElementById("canvasConsole");
  if (!box) return;
  box.innerHTML = "";
  box.classList.remove("open");
}

export function appendCanvasLog(level, text) {
  const box = document.getElementById("canvasConsole");
  if (!box) return;
  box.classList.add("open");
  const line = document.createElement("div");
  line.className = level === "error" ? "canvas-log-err" : "canvas-log-info";
  line.textContent = (level === "error" ? "⚠ " : "› ") + text;
  box.appendChild(line);
  box.scrollTop = box.scrollHeight;
}

export function switchCanvasTab(tabName) {
  const stage = document.getElementById("canvasStage");
  const edWrap = document.getElementById("canvasEditorWrap");
  const btnPrev = document.getElementById("canvasTabPreview");
  const btnCode = document.getElementById("canvasTabCode");
  const isCode = tabName === "code";
  if (stage) stage.classList.toggle("hidden", isCode);
  if (edWrap) edWrap.classList.toggle("active", isCode);
  if (btnPrev) btnPrev.classList.toggle("active", !isCode);
  if (btnCode) btnCode.classList.toggle("active", isCode);
  if (isCode) {
    const ed = document.getElementById("canvasCodeEditor");
    if (ed) ed.focus();
  }
}

export function toggleCanvasViewport() {
  const frame = document.getElementById("canvasFrame");
  if (frame) frame.classList.toggle("mobile-view");
}

export function toggleCanvasPanel(forceState = null, settings = {}, onHint = null) {
  if (forceState === true && settings.enable_canvas === false) {
    if (onHint) onHint("Live Canvas выключен в настройках");
    return;
  }
  const panel = document.getElementById("canvasPanel");
  if (!panel) return;
  if (forceState === null) panel.classList.toggle("open");
  else panel.classList.toggle("open", !!forceState);
}

export function buildRunnableHtml(code, lang = "html") {
  const raw = String(code || "");
  const cleanLang = String(lang || "html").toLowerCase().trim();
  const safeScript = raw.replace(/<\/script>/gi, "<\\/script>");

  if (cleanLang === "svg" || (!/<html/i.test(raw) && /^\s*<svg[\s>]/i.test(raw))) {
    return `<!DOCTYPE html><html><head><meta charset="utf-8">${CANVAS_CONSOLE_HOOK}<style>html,body{margin:0;width:100%;height:100%;background:#121216;display:flex;align-items:center;justify-content:center;overflow:auto;}svg{max-width:96%;max-height:96%;}</style></head><body>${raw}</body></html>`;
  }
  if (cleanLang === "js" || cleanLang === "javascript") {
    return (
      `<!DOCTYPE html><html><head><meta charset="utf-8">${CANVAS_CONSOLE_HOOK}` +
      `<style>html,body{margin:0;padding:0;width:100%;height:100%;background:#121216;color:#ececef;font-family:monospace;overflow:auto;}canvas{display:block;}</style></head>` +
      `<body><canvas id="c"></canvas><script>` +
      `const c=document.getElementById("c");c.width=window.innerWidth;c.height=window.innerHeight;` +
      `const _origById=document.getElementById.bind(document);document.getElementById=function(id){return _origById(id)||c;};` +
      `${safeScript}<\/script></body></html>`
    );
  }
  if (/<html[\s>]/i.test(raw) || /<!doctype/i.test(raw)) {
    return injectCanvasHook(raw);
  }
  return `<!DOCTYPE html><html><head><meta charset="utf-8">${CANVAS_CONSOLE_HOOK}<style>body{margin:0;background:#121216;color:#ececef;font-family:system-ui,sans-serif;}</style></head><body>${raw}</body></html>`;
}

export function renderInCanvas(code, lang = "html", title = "Live Canvas", filePath = "", settings = {}, onHint = null) {
  if (settings.enable_canvas === false) {
    if (onHint) onHint("Включи Live Canvas в настройках");
    return;
  }
  toggleCanvasPanel(true, settings, onHint);
  resetCanvasConsole();

  canvasCurrentCode = String(code || "");
  canvasCurrentLang = String(lang || "html");
  canvasCurrentFilePath = String(filePath || "");

  const titleEl = document.getElementById("canvasTitle");
  if (titleEl) titleEl.textContent = "🖼 " + (title || "Live Canvas");

  const ed = document.getElementById("canvasCodeEditor");
  if (ed) ed.value = canvasCurrentCode;

  switchCanvasTab("preview");
  const frame = document.getElementById("canvasFrame");
  frame.setAttribute("sandbox", "allow-scripts allow-modals allow-forms");
  frame.removeAttribute("src");
  frame.srcdoc = buildRunnableHtml(canvasCurrentCode, canvasCurrentLang);
}

function normalizeProjectRelPath(rawPath, projectsDir) {
  let clean = String(rawPath || "").replace(/\\/g, "/");
  const normRoot = String(projectsDir || "").replace(/\\/g, "/").replace(/\/+$/, "");
  if (normRoot && clean.toLowerCase().startsWith((normRoot + "/").toLowerCase())) {
    clean = clean.slice(normRoot.length + 1);
  }
  return clean.replace(/^\/+/, "");
}

export function openProjectFileInCanvas(relPath, codeContent = "", settings = {}, projectsDir = "") {
  if (settings.enable_canvas === false) return;
  toggleCanvasPanel(true, settings);
  resetCanvasConsole();

  const cleanRel = normalizeProjectRelPath(relPath, projectsDir);
  canvasCurrentFilePath = cleanRel;
  canvasCurrentLang = "html";
  if (codeContent) canvasCurrentCode = codeContent;

  const titleEl = document.getElementById("canvasTitle");
  if (titleEl) titleEl.textContent = "🖼 " + (cleanRel.split("/").pop() || "Project");

  const ed = document.getElementById("canvasCodeEditor");
  if (ed && codeContent) ed.value = codeContent;

  switchCanvasTab("preview");
  const frame = document.getElementById("canvasFrame");
  frame.removeAttribute("srcdoc");

  const isStillAbsolute = /^[a-zA-Z]:\//.test(cleanRel);
  if (PREVIEW_ORIGIN && !isStillAbsolute) {
    frame.setAttribute("sandbox", "allow-scripts allow-modals allow-forms allow-same-origin");
    frame.src = PREVIEW_ORIGIN + "/preview/" + encodeURI(cleanRel) + "?t=" + Date.now();
  } else {
    frame.setAttribute("sandbox", "allow-scripts allow-modals allow-forms");
    frame.srcdoc = buildRunnableHtml(canvasCurrentCode, "html");
  }
}

export function applyCanvasEditor(settings = {}, onHint = null) {
  const ed = document.getElementById("canvasCodeEditor");
  if (!ed) return;
  const updated = ed.value;
  const curTitle = (document.getElementById("canvasTitle")?.textContent || "Live Canvas").replace(/^🖼\s*/, "");
  renderInCanvas(updated, canvasCurrentLang, curTitle, canvasCurrentFilePath, settings, onHint);
}

export async function saveCanvasToProject(onHint = null) {
  const ed = document.getElementById("canvasCodeEditor");
  const content = ed ? ed.value : canvasCurrentCode;
  if (!content.trim()) return;
  const defaultPath = canvasCurrentFilePath || "canvas_app/index.html";
  const targetPath = prompt("Куда сохранить в папке проектов (относительный путь):", defaultPath);
  if (!targetPath || !targetPath.trim()) return;
  try {
    const res = await fetch("/api/canvas/save", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ path: targetPath.trim(), content })
    });
    const data = await res.json();
    if (data.ok) {
      canvasCurrentFilePath = targetPath.trim();
      if (onHint) onHint("Сохранено в проект: " + targetPath.trim());
    } else {
      alert(data.output || "Ошибка сохранения");
    }
  } catch (e) {
    alert("Ошибка сохранения: " + e.message);
  }
}

export function clearCanvas() {
  canvasCurrentCode = "";
  canvasCurrentFilePath = "";
  resetCanvasConsole();
  const ed = document.getElementById("canvasCodeEditor");
  if (ed) ed.value = "";
  const frame = document.getElementById("canvasFrame");
  if (frame) {
    frame.removeAttribute("src");
    frame.srcdoc = "";
  }
}

export function openBlockInCanvas(btn, settings = {}, onHint = null) {
  const block = btn.closest(".code-block");
  if (!block) return;
  const lang = (btn.getAttribute("data-lang") || "html").toLowerCase();
  const code = block.querySelector("code")?.textContent || "";
  const mdBody = block.closest(".md-body");

  if (mdBody && /^(html|htm|js|javascript)$/i.test(lang)) {
    const allBlocks = Array.from(mdBody.querySelectorAll(".code-block"));
    let htmlPart = "";
    const cssParts = [];
    const jsParts = [];
    allBlocks.forEach((b) => {
      const bLang = (b.querySelector(".code-head span")?.textContent || "").toLowerCase().trim();
      const bCode = b.querySelector("code")?.textContent || "";
      if (/^(html|htm)$/i.test(bLang) && !htmlPart) htmlPart = bCode;
      else if (bLang === "css") cssParts.push(bCode);
      else if (/^(js|javascript)$/i.test(bLang)) jsParts.push(bCode);
    });

    if (htmlPart && (cssParts.length || jsParts.length)) {
      let combined = htmlPart;
      if (cssParts.length) {
        const styleTag = `<style>\n${cssParts.join("\n")}\n</style>`;
        combined = /<\/head>/i.test(combined)
          ? combined.replace(/<\/head>/i, () => `${styleTag}\n</head>`)
          : `${styleTag}\n${combined}`;
      }
      if (jsParts.length) {
        const safeJs = jsParts.join("\n").replace(/<\/script>/gi, "<\\/script>");
        const scriptTag = `<script>\n${safeJs}\n<\/script>`;
        combined = /<\/body>/i.test(combined)
          ? combined.replace(/<\/body>/i, () => `${scriptTag}\n</body>`)
          : `${combined}\n${scriptTag}`;
      }
      renderInCanvas(combined, "html", "Combined App", "", settings, onHint);
      return;
    }
  }
  renderInCanvas(code, lang, "Live Canvas", "", settings, onHint);
}

export function initCanvasSubsystem() {
  window.addEventListener("message", (e) => {
    const frame = document.getElementById("canvasFrame");
    if (!frame || e.source !== frame.contentWindow) return;
    if (e.data && e.data.__kasperCanvasLog) {
      appendCanvasLog(e.data.level || "info", e.data.text || "");
    }
  });

  const panel = document.getElementById("canvasPanel");
  const resizer = document.getElementById("canvasResizer");
  if (!panel || !resizer) return;
  let dragging = false;
  resizer.addEventListener("mousedown", (e) => {
    e.preventDefault();
    dragging = true;
    panel.classList.add("resizing");
  });
  document.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const newW = window.innerWidth - e.clientX;
    const clamped = Math.min(window.innerWidth * 0.8, Math.max(320, newW));
    panel.style.width = clamped + "px";
  });
  document.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false;
    panel.classList.remove("resizing");
  });
}
