import {
  ACCESS_MODES,
  REASONING_STEPS,
  SESSION_TOKEN,
  SETTINGS_BOOL_KEYS,
  SLASH_COMMANDS,
  WORK_DIR,
  apiHeaders,
  escapeHtml,
  nowHHMM
} from "./constants.js";
import {
  extractToolCalls,
  formatMarkdown,
  stripIncompleteToolTag
} from "./markdown.js";
import {
  applyCanvasEditor,
  clearCanvas,
  initCanvasSubsystem,
  openBlockInCanvas,
  openProjectFileInCanvas,
  renderInCanvas,
  saveCanvasToProject,
  switchCanvasTab,
  toggleCanvasPanel,
  toggleCanvasViewport
} from "./canvas.js";
import {
  applyFontFamily,
  applyFontWeight,
  applyTheme,
  applyUniqueTheme,
  fitChatBgVideo,
  getActiveMascotSrc,
  getDraftUniqueTheme,
  initThemeWatchers,
  onVideoDimInput,
  onVideoScaleInput,
  openThemesFolder,
  renderUniqueThemesGrid,
  setDraftUniqueTheme,
  toggleUniqueThemesPanel
} from "./themes.js";

let appState = {
  active_provider_id: "nvidia",
  access_mode: "ask",
  settings: {},
  macros: [],
  providers: [],
  chats: []
};

let currentChatId = null;
let pendingImages = [];
let isGenerating = false;
let abortController = null;
let pendingPermissionResolver = null;
let modalEditId = null;
let slashSelectedIndex = 0;
let idleTimer = null;
let lastSeenClipboard = "";
let installedPlugins = [];
let chatFontSize = Number(localStorage.getItem("kasper_font_size")) || 13.5;
let sharedAudioCtx = null;

function setHint(txt) {
  const el = document.getElementById("statusHint");
  if (el) el.textContent = txt;
}

function getTempValue() {
  const raw = appState.settings && appState.settings.temperature;
  const num = Number(raw ?? 0.35);
  return Number.isFinite(num) ? Math.min(1.5, Math.max(0, num)) : 0.35;
}

function getProjectsDir() {
  return (appState.settings && appState.settings.projects_dir) || WORK_DIR;
}

function getActiveProvider() {
  if (!Array.isArray(appState.providers) || appState.providers.length === 0) return null;
  return appState.providers.find((p) => p.id === appState.active_provider_id) || appState.providers[0];
}

function getActiveChat() {
  return appState.chats.find((c) => c.id === currentChatId);
}

function toggleTopMenu(forceState = null, ev = null) {
  if (ev) ev.stopPropagation();
  const drop = document.getElementById("topDropdown");
  if (!drop) return;
  if (forceState === null) drop.classList.toggle("open");
  else drop.classList.toggle("open", !!forceState);
}

function playDoneChime(force = false) {
  if (!force && !(appState.settings && appState.settings.enable_sound)) return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!sharedAudioCtx || sharedAudioCtx.state === "closed") {
      sharedAudioCtx = new AudioCtx();
    }
    if (sharedAudioCtx.state === "suspended") {
      sharedAudioCtx.resume().catch(() => {});
    }
    const ctx = sharedAudioCtx;
    const now = ctx.currentTime;
    [587.33, 880.0].forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(freq, now + i * 0.09);
      gain.gain.setValueAtTime(0.08, now + i * 0.09);
      gain.gain.exponentialRampToValueAtTime(0.001, now + i * 0.09 + 0.16);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + i * 0.09);
      osc.stop(now + i * 0.09 + 0.17);
    });
  } catch (e) {}
}

function buildThinkingSummaryHTML(isDancing = true) {
  const s = appState.settings || {};
  if (s.enable_emotions === false) {
    return "✻ Thinking…";
  }
  const cls = isDancing ? "mini-kasper-dancer" : "mini-kasper-dancer paused";
  return `<span class="thinking-summary-row"><span>✻ Thinking…</span><span class="mini-kasper-stage"><img class="${cls}" src="${getActiveMascotSrc()}" alt="Kasper" /><span class="mini-music-note">♪</span></span></span>`;
}

function setMascotState(mood) {
  const wrap = document.getElementById("mascotWrap");
  if (!wrap) return;
  wrap.classList.remove("idle", "thinking", "coding", "pcwork", "happy", "error", "sleep");
  const s = appState.settings || {};
  if (s.enable_emotions === false) {
    if (mood === "thinking" || mood === "pcwork") wrap.classList.add("thinking");
    return;
  }
  if (s.chat_profile === "code" && mood !== "error" && mood !== "sleep") {
    wrap.classList.add("coding");
  }
  if (mood) wrap.classList.add(mood);
}

function pokeMascot() {
  setMascotState("happy");
  playDoneChime(false);
  setTimeout(() => {
    if (!isGenerating) setMascotState("idle");
  }, 1300);
}

function resetIdleTimer() {
  if (idleTimer) clearTimeout(idleTimer);
  if (!isGenerating) setMascotState("idle");
  idleTimer = setTimeout(() => {
    if (!isGenerating) setMascotState("sleep");
  }, 180000);
}

function syncReasoningUI() {
  const s = appState.settings || {};
  const curId = s.reasoning_level || "medium";
  let idx = REASONING_STEPS.findIndex((x) => x.id === curId);
  if (idx < 0) idx = 2;
  const stepObj = REASONING_STEPS[idx];

  const wrap = document.getElementById("reasoningControlWrap");
  if (wrap) wrap.classList.toggle("hidden", s.enable_reasoning_level === false);

  const topSlider = document.getElementById("reasoningSlider");
  const topLabel = document.getElementById("reasoningValLabel");
  if (topSlider) topSlider.value = String(idx);
  if (topLabel) topLabel.textContent = stepObj.label;

  const cfgSlider = document.getElementById("cfg_reasoning_slider");
  const cfgLabel = document.getElementById("cfg_reasoning_val");
  if (cfgSlider) cfgSlider.value = String(idx);
  if (cfgLabel) cfgLabel.textContent = stepObj.label;
}

function onReasoningSliderInput(rawIdx) {
  const idx = Math.min(3, Math.max(0, Number(rawIdx) || 0));
  const stepObj = REASONING_STEPS[idx];
  appState.settings.reasoning_level = stepObj.id;
  syncReasoningUI();
}

async function onReasoningSliderChange(rawIdx) {
  onReasoningSliderInput(rawIdx);
  await persistState();
}

function updateTopPills() {
  const s = appState.settings || {};

  if (s.enable_swarm === false) s.swarm_active = false;
  if (s.enable_battle === false) s.battle_active = false;
  if (s.enable_canvas === false) toggleCanvasPanel(false, s, setHint);
  if (s.enable_profile_switch === false) s.chat_profile = "everyday";

  syncReasoningUI();

  const profBtn = document.getElementById("profileMenuItem");
  const showProf = s.enable_profile_switch !== false;
  if (profBtn) {
    if (s.chat_profile === "code") {
      profBtn.textContent = "💻 Критерий: Код";
      profBtn.className = "menu-drop-item active-cyan" + (showProf ? "" : " hidden");
    } else {
      profBtn.textContent = "💬 Критерий: Повседнев";
      profBtn.className = "menu-drop-item active-ok" + (showProf ? "" : " hidden");
    }
  }

  const swarmBtn = document.getElementById("swarmMenuItem");
  const showSwarm = s.enable_swarm === true;
  if (swarmBtn) {
    swarmBtn.textContent = s.swarm_active ? "🐝 Рой агентов: ВКЛ" : "🐝 Рой агентов: ВЫКЛ";
    swarmBtn.className = "menu-drop-item" + (s.swarm_active ? " active-gold" : "") + (showSwarm ? "" : " hidden");
  }

  const batBtn = document.getElementById("battleMenuItem");
  const showBat = s.enable_battle !== false;
  if (batBtn) {
    batBtn.textContent = s.battle_active ? "⚔️ Битва ИИ: ВКЛ" : "⚔️ Битва ИИ: ВЫКЛ";
    batBtn.className = "menu-drop-item" + (s.battle_active ? " active-pink" : "") + (showBat ? "" : " hidden");
  }

  const canBtn = document.getElementById("canvasMenuItem");
  const showCan = s.enable_canvas !== false;
  if (canBtn) canBtn.classList.toggle("hidden", !showCan);

  const circleBtn = document.getElementById("circleDockBtn");
  if (circleBtn) circleBtn.style.display = s.enable_circle_search === false ? "none" : "";

  const plugBadge = document.getElementById("pluginsMenuBadge");
  if (plugBadge) {
    if (s.enable_plugins === false) {
      plugBadge.textContent = "ВЫКЛ";
      plugBadge.style.color = "var(--text-muted)";
    } else {
      const activeCnt = installedPlugins.filter((p) => p.enabled).length;
      plugBadge.textContent = installedPlugins.length ? `${activeCnt}/${installedPlugins.length}` : "";
      plugBadge.style.color = "var(--cyan)";
    }
  }

  const sep = document.getElementById("menuModesSep");
  if (sep) sep.classList.toggle("hidden", !(showProf || showSwarm || showBat || showCan));
}

async function cycleProfile() {
  if (appState.settings.enable_profile_switch === false) return;
  appState.settings.chat_profile = appState.settings.chat_profile === "code" ? "everyday" : "code";
  updateTopPills();
  setMascotState("idle");
  await persistState();
}

async function toggleSwarmMode() {
  if (!appState.settings.enable_swarm) return;
  appState.settings.swarm_active = !appState.settings.swarm_active;
  if (appState.settings.swarm_active) appState.settings.battle_active = false;
  updateTopPills();
  await persistState();
}

async function toggleBattleMode() {
  if (appState.settings.enable_battle === false) return;
  appState.settings.battle_active = !appState.settings.battle_active;
  if (appState.settings.battle_active) appState.settings.swarm_active = false;
  updateTopPills();
  await persistState();
}

function buildSystemPrompt(memoryContent = "", isBattleFighter = false, swarmRole = "") {
  const s = appState.settings || {};
  const ruRule = s.ru_thinking
    ? "ВАЖНО: Всегда веди свои внутренние размышления (thinking / reasoning), анализ и итоговый ответ пользователю строго на русском языке."
    : "Отвечай пользователю на русском языке.";

  let profileRule = "";
  if (s.enable_profile_switch !== false) {
    profileRule = s.chat_profile === "code"
      ? "КРИТЕРИЙ: [РЕЖИМ КОДА] — строгий инженерный стиль, готовый рабочий код, точные команды и проверка ошибок."
      : "КРИТЕРИЙ: [ПОВСЕДНЕВ] — живое и понятное общение простым языком без лишнего жаргона.";
  }

  let reasoningRule = "";
  const lvl = s.reasoning_level || "medium";
  if (lvl === "off") reasoningRule = "ГЛУБИНА РАССУЖДЕНИЯ: [ВЫКЛЮЧЕНА] — отвечай сразу по существу без долгих размышлений.";
  else if (lvl === "low") reasoningRule = "ГЛУБИНА РАССУЖДЕНИЯ: [НИЗКАЯ] — быстро и прямо по сути.";
  else if (lvl === "high") reasoningRule = "ГЛУБИНА РАССУЖДЕНИЯ: [МАКСИМАЛЬНАЯ] — глубокий пошаговый разбор всех деталей и рисков.";
  else reasoningRule = "ГЛУБИНА РАССУЖДЕНИЯ: [СРЕДНЯЯ] — чёткая логика и структура.";

  let swarmRule = "";
  if (swarmRole === "architect") {
    swarmRule = "\nЭТАП 1 — АРХИТЕКТОР: Составь чёткий план действий, структуру файлов и риски для последнего запроса пользователя.";
  } else if (swarmRole === "coder") {
    swarmRule = "\nЭТАП 2 — КОДЕР: Опираясь на план архитектора, реализуй решение и создай/обнови нужные файлы через инструменты.";
  } else if (swarmRole === "tester") {
    swarmRule = "\nЭТАП 3 — ТЕСТИРОВЩИК: Проверь результат (запуском скрипта, проверкой синтаксиса или вывода) и дай финальный итог.";
  }

  const memBlock = (s.enable_memory !== false && memoryContent) ? `\n\n[ДОЛГАЯ ПАМЯТЬ]\n${memoryContent}\n` : "";

  if (appState.access_mode === "chat" || isBattleFighter) {
    return `Ты — Kasper, ИИ-ассистент в терминале.\n${profileRule}\n${reasoningRule}\n${ruRule}${swarmRule}${memBlock}`;
  }

  const projDir = getProjectsDir();
  const tools = [
    `"create_project" — создать отдельную папку для нового проекта внутри папки проектов и (опционально) начальные файлы. Аргументы: {"name": "имя_проекта", "files": {"index.html": "..."}}`,
    `"powershell" — выполнить команду PowerShell (выполняется в папке проектов). Аргументы: {"command": "..."}`,
    `"read_file" — прочитать файл (для больших файлов можно указать диапазон строк). Аргументы: {"path": "...", "start_line": 1, "end_line": 250}`,
    `"edit_file" — точечно заменить фрагмент текста в существующем файле (предпочтительно для правок в коде, с авто-бэкапом!). Аргументы: {"path": "...", "old_text": "точный старый кусок кода", "new_text": "новый кусок кода"}`,
    `"write_file" — создать новый файл или полностью перезаписать небольшой файл (с авто-бэкапом). Аргументы: {"path": "имя_проекта/файл", "content": "..."}`,
    `"list_dir" — показать список файлов и папок. Аргументы: {"path": "..."}`
  ];
  if (s.enable_canvas !== false) tools.push(`"open_canvas" — открыть интерактивный Live Canvas справа с готовым HTML/CSS/JS или SVG. Аргументы: {"title": "Название", "lang": "html", "code": "..."}`);
  if (s.enable_screenshot !== false) tools.push(`"screenshot" — сделать скриншот экрана. Аргументы: {}`);
  if (s.enable_gui_control) tools.push(`"gui_input" — мышь/клавиатура. Аргументы: {"action": "click|double_click|right_click|move|scroll|type|hotkey", "x": 0, "y": 0, "text": "", "keys": "", "delta": -300}`);
  if (s.enable_web !== false) tools.push(`"fetch_url" — прочитать веб-страницу. Аргументы: {"url": "https://..."}`);
  if (s.enable_doc_reader !== false) tools.push(`"read_doc" — прочитать ZIP, DOCX, XLSX или PDF. Аргументы: {"path": "..."}`);
  if (s.enable_smart_index !== false) tools.push(`"search_index" — поиск по проиндексированным файлам. Аргументы: {"folder": "...", "query": "..."}`);
  if (s.enable_memory !== false) tools.push(`"save_memory" — записать факт в MEMORY.md. Аргументы: {"note": "..."}`);

  let claudeSkillsBlock = "";
  if (s.enable_plugins !== false) {
    const activePl = installedPlugins.filter((p) => p.enabled);
    const skillItems = [];
    activePl.forEach((p) => {
      (p.skills || []).forEach((sk) => {
        skillItems.push(`- ${sk.name}: ${sk.description}`);
      });
      if (p.kind === "python") {
        tools.push(`"plugin_${p.id}" — плагин «${p.title}»: ${p.description}. Аргументы: {"query": "...", "args": {...}}`);
      }
      Object.keys(p.mcp_servers || {}).forEach((srv) => {
        const sClean = srv.replace(/[^A-Za-z0-9_]/g, "_").replace(/^_+|_+$/g, "") || "srv";
        tools.push(`"mcp__${sClean}__*" — инструменты MCP-сервера Claude «${srv}»`);
      });
    });
    if (skillItems.length) {
      tools.push(`"read_skill" — загрузить полную инструкцию навыка Claude Code. Аргументы: {"skill_name": "..."}`);
      claudeSkillsBlock = `\n\n[АКТИВНЫЕ НАВЫКИ CLAUDE CODE]\nЕсли задача подходит под один из навыков ниже, СНАЧАЛА вызови read_skill({"skill_name": "..."}) и следуй его инструкциям:\n${skillItems.join("\n")}`;
    }
  }

  return `Ты — Kasper, автономный ИИ-агент в Windows. Пользовательская папка для проектов: ${projDir}.
ПРАВИЛО ПРОЕКТОВ: Все относительные пути работают от ${projDir}. Когда пользователь просит создать проект, сайт, бота, игру или скрипт — ОБЯЗАТЕЛЬНО создай для него отдельную подпапку с понятным названием внутри ${projDir} (вызови create_project или укажи путь вида "название_проекта/файл" в write_file) и складывай все файлы этого проекта только в эту подпапку.
${profileRule}
${reasoningRule}
${ruRule}${swarmRule}${memBlock}

Инструменты:
${tools.map((t, i) => `${i + 1}. ${t}`).join("\n")}${claudeSkillsBlock}

КРИТИЧЕСКИЕ ПРАВИЛА РАБОТЫ АГЕНТА:
1. Вызывай инструменты напрямую (через function calling / tool_calls; если нативные tools недоступны — через блок <tool_call>{"tool": "...", "args": {...}}</tool_call>).
2. НИКОГДА не пиши «Посмотрим структуру...», «Давайте прочитаю...», «Сейчас исправлю...», «Проверим файл...» без реального вызова инструмента в этом же шаге!
3. НИКОГДА не пиши «Я исправил файл» и не показывай правку просто в чате, пока реально не применил её через edit_file или write_file.
4. Для правки существующих файлов предпочитай edit_file (точечная замена), а не перезапись всего файла.
5. Не останавливайся на полпути: выполняй шаги один за другим (изучение → правка → сборка/проверка), пока задача полностью не выполнена.`;
}

async function hideToTray() {
  try {
    await fetch("/api/hide_tray", { method: "POST", headers: apiHeaders(), body: "{}" });
  } catch (e) {}
}

function pruneOldImagesInChat(chat, keepRecentMediaMsgs = 6, maxChatBytes = 12 * 1024 * 1024) {
  if (!chat || !Array.isArray(chat.messages)) return;
  const mediaMsgIndices = [];
  let approxBytes = 0;
  for (let i = 0; i < chat.messages.length; i++) {
    const m = chat.messages[i];
    let msgMediaBytes = 0;
    if (Array.isArray(m.images)) {
      m.images.forEach((src) => { msgMediaBytes += String(src || "").length; });
    }
    if (m.toolAction && m.toolAction.screenshot_url) {
      msgMediaBytes += String(m.toolAction.screenshot_url).length;
    }
    if (Array.isArray(m.toolActions)) {
      m.toolActions.forEach((ta) => {
        if (ta && ta.screenshot_url) msgMediaBytes += String(ta.screenshot_url).length;
      });
    }
    if (msgMediaBytes > 0) {
      mediaMsgIndices.push({ idx: i, bytes: msgMediaBytes });
      approxBytes += msgMediaBytes;
    }
  }
  if (approxBytes <= maxChatBytes && mediaMsgIndices.length <= keepRecentMediaMsgs * 2) {
    return;
  }
  const keepStart = Math.max(0, mediaMsgIndices.length - keepRecentMediaMsgs);
  for (let k = 0; k < keepStart; k++) {
    const m = chat.messages[mediaMsgIndices[k].idx];
    if (Array.isArray(m.images)) m.images = [];
    if (m.toolAction && m.toolAction.screenshot_url) delete m.toolAction.screenshot_url;
    if (Array.isArray(m.toolActions)) {
      m.toolActions.forEach((ta) => {
        if (ta && ta.screenshot_url) delete ta.screenshot_url;
      });
    }
  }
}

async function persistState() {
  try {
    await fetch("/api/config/save", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({
        active_provider_id: appState.active_provider_id,
        access_mode: appState.access_mode,
        settings: appState.settings,
        macros: appState.macros,
        providers: appState.providers,
        chat_order: appState.chats.map((c) => c.id).filter(Boolean)
      })
    });
  } catch (e) {}
}

async function persistFullState() {
  try {
    await fetch("/api/save", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify(appState)
    });
  } catch (e) {}
}

async function persistChat(chat) {
  if (!chat || !chat.id) return;
  pruneOldImagesInChat(chat);
  try {
    await fetch("/api/chat/save", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ chat })
    });
  } catch (e) {}
}

function toggleSidebar() {
  document.getElementById("sidebar")?.classList.toggle("collapsed");
}

function cycleAccessMode() {
  const idx = ACCESS_MODES.findIndex((m) => m.id === appState.access_mode);
  appState.access_mode = ACCESS_MODES[(idx + 1) % ACCESS_MODES.length].id;
  updateModeLabel();
  persistState();
}

function updateModeLabel() {
  const m = ACCESS_MODES.find((x) => x.id === appState.access_mode) || ACCESS_MODES[0];
  const el = document.getElementById("modeToggle");
  if (!el) return;
  el.textContent = m.label;
  el.className = "mode-toggle " + m.cls;
}

function renderMacroBar() {
  const bar = document.getElementById("macroBar");
  if (!bar) return;
  if (!appState.settings || appState.settings.enable_macros === false) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  bar.innerHTML = "";
  (appState.macros || []).forEach((m) => {
    const btn = document.createElement("button");
    btn.className = "macro-chip";
    btn.textContent = m.label;
    btn.addEventListener("click", () => {
      if (!isGenerating) {
        document.getElementById("promptInput").value = m.prompt;
        sendMessage();
      }
    });
    bar.appendChild(btn);
  });
}

function renderSelectors() {
  const provSel = document.getElementById("providerSelect");
  const modSel = document.getElementById("modelSelect");
  const dot = document.getElementById("keyDot");
  if (!provSel || !modSel) return;

  provSel.innerHTML = "";
  appState.providers.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = p.name;
    if (p.id === appState.active_provider_id) opt.selected = true;
    provSel.appendChild(opt);
  });

  const active = getActiveProvider();
  if (!active) return;
  if (dot) {
    dot.className = (active.api_key && active.api_key.trim().length > 2) ? "status-dot ok" : "status-dot no";
  }

  modSel.innerHTML = "";
  const list = active.models && active.models.length ? [...active.models] : [active.selected_model || "gpt-4o"];
  if (active.selected_model && !list.includes(active.selected_model)) {
    list.unshift(active.selected_model);
  }
  list.forEach((m) => {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = m;
    if (m === active.selected_model) opt.selected = true;
    modSel.appendChild(opt);
  });
}

async function onProviderChange() {
  appState.active_provider_id = document.getElementById("providerSelect").value;
  renderSelectors();
  renderTerminal();
  await persistState();
}

async function onModelChange() {
  const active = getActiveProvider();
  if (!active) return;
  active.selected_model = document.getElementById("modelSelect").value;
  renderTerminal();
  await persistState();
}

async function addCustomModelPrompt() {
  const active = getActiveProvider();
  if (!active) return;
  const modelId = prompt(`ID модели для ${active.name}:`);
  if (!modelId || !modelId.trim()) return;
  const clean = modelId.trim();
  if (!Array.isArray(active.models)) active.models = [];
  if (!active.models.includes(clean)) active.models.unshift(clean);
  active.selected_model = clean;
  renderSelectors();
  renderTerminal();
  await persistState();
}

async function fetchProviderModels() {
  const active = getActiveProvider();
  if (!active || !active.base_url) return;
  setHint(`Запрос моделей с ${active.name}...`);
  try {
    const res = await fetch("/api/models", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ base_url: active.base_url, api_key: active.api_key })
    });
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    if (data.models && data.models.length > 0) {
      active.models = data.models;
      if (!active.models.includes(active.selected_model)) {
        active.selected_model = active.models[0];
      }
      renderSelectors();
      renderTerminal();
      await persistState();
      setHint(`Загружено моделей: ${data.models.length}`);
    } else {
      setHint("Список моделей пуст");
    }
  } catch (e) {
    setHint("Ошибка: " + e.message);
  }
}

function switchSettingsTab(tabName, btnEl = null) {
  document.querySelectorAll("#settingsModal .prov-tab").forEach((b) => b.classList.remove("active"));
  const targetBtn = btnEl || document.querySelector(`#settingsModal .prov-tab[data-tab="${tabName}"]`);
  if (targetBtn) targetBtn.classList.add("active");
  document.querySelectorAll(".settings-pane").forEach((p) => p.classList.remove("active"));
  const pane = document.getElementById("pane_" + tabName);
  if (pane) pane.classList.add("active");
}

function renderFightersChecklist() {
  const box = document.getElementById("fightersChecklist");
  if (!box) return;
  box.innerHTML = "";
  const selected = new Set((appState.settings && appState.settings.battle_fighters) || []);
  appState.providers.forEach((p) => {
    (p.models || []).forEach((m) => {
      const key = `${p.id}::${m}`;
      const row = document.createElement("label");
      row.className = "fighter-chk-row";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.value = key;
      chk.checked = selected.has(key);
      const span = document.createElement("span");
      span.textContent = `[${p.name}] ${m}`;
      row.appendChild(chk);
      row.appendChild(span);
      box.appendChild(row);
    });
  });
}

function openSettingsModal(initialTab = "brain") {
  const s = appState.settings || {};
  SETTINGS_BOOL_KEYS.forEach((k) => {
    const el = document.getElementById("cfg_" + k);
    if (el) el.checked = !!s[k];
  });
  document.getElementById("cfg_projects_dir").value = s.projects_dir || WORK_DIR;
  document.getElementById("cfg_tg_token").value = s.tg_token || "";
  document.getElementById("cfg_tg_chat_id").value = s.tg_chat_id || "";
  document.getElementById("cfg_nim_relay_url").value = s.nim_relay_url || "";
  document.getElementById("cfg_proxy_url").value = s.proxy_url || "";
  if (document.body.classList.contains("mini-mode")) {
    requestMiniModeToggle(false);
  }
  document.getElementById("cfg_circle_hotkey").value = s.circle_hotkey ?? "Ctrl+Shift+Space";
  document.getElementById("cfg_jarvis_ptt_hotkey").value = s.jarvis_ptt_hotkey ?? "Ctrl+Space";
  document.getElementById("cfg_mini_hotkey").value = s.mini_hotkey ?? "Ctrl+Shift+M";
  refreshCircleHotkeyStatus();
  document.getElementById("cfg_theme").value = s.theme || "amber";
  document.getElementById("cfg_font_family").value = s.font_family || "'Cascadia Code', 'JetBrains Mono', monospace";
  applyFontWeight(s.font_weight || 400);
  setDraftUniqueTheme(s.unique_theme || "");
  const dimPct = Math.round(Number(s.video_dim ?? 0.55) * 100);
  document.getElementById("cfg_video_dim").value = String(dimPct);
  document.getElementById("cfg_video_dim_val").textContent = dimPct + "%";
  const scalePct = Math.round(Number(s.video_scale ?? 1.0) * 100);
  document.getElementById("cfg_video_scale").value = String(scalePct);
  document.getElementById("cfg_video_scale_val").textContent = scalePct === 100 ? "100% (Авто)" : scalePct + "%";
  renderUniqueThemesGrid();
  document.getElementById("cfg_temperature").value = getTempValue();
  syncReasoningUI();
  renderFightersChecklist();
  refreshPluginsList();
  modalEditId = appState.active_provider_id;
  renderModalTabs();
  loadProviderIntoForm(modalEditId);
  switchSettingsTab(initialTab);
  document.getElementById("settingsModal").classList.add("open");
}

function closeSettingsModal() {
  document.querySelectorAll("#uniqueThemesGrid video").forEach((v) => v.pause());
  document.getElementById("settingsModal").classList.remove("open");
  document.getElementById("richTooltip").classList.remove("visible");
  applyTheme((appState.settings && appState.settings.theme) || "amber");
  applyFontFamily(appState.settings && appState.settings.font_family);
  applyFontWeight((appState.settings && appState.settings.font_weight) || 400);
  applyUniqueTheme(
    (appState.settings && appState.settings.unique_theme) || "",
    appState.settings && appState.settings.video_dim !== undefined ? appState.settings.video_dim : 0.55,
    appState.settings && appState.settings.video_scale !== undefined ? appState.settings.video_scale : 1.0
  );
}

async function saveSettingsModal() {
  const nextSettings = { ...appState.settings };
  SETTINGS_BOOL_KEYS.forEach((k) => {
    const el = document.getElementById("cfg_" + k);
    if (el) nextSettings[k] = el.checked;
  });
  nextSettings.projects_dir = document.getElementById("cfg_projects_dir").value.trim() || WORK_DIR;
  nextSettings.tg_token = document.getElementById("cfg_tg_token").value.trim();
  nextSettings.tg_chat_id = document.getElementById("cfg_tg_chat_id").value.trim();
  nextSettings.nim_relay_url = document.getElementById("cfg_nim_relay_url").value.trim();
  nextSettings.proxy_url = document.getElementById("cfg_proxy_url").value.trim();
  nextSettings.circle_hotkey = document.getElementById("cfg_circle_hotkey").value.trim();
  nextSettings.jarvis_ptt_hotkey = document.getElementById("cfg_jarvis_ptt_hotkey").value.trim();
  nextSettings.mini_hotkey = document.getElementById("cfg_mini_hotkey").value.trim();
  nextSettings.theme = document.getElementById("cfg_theme").value;
  nextSettings.font_family = document.getElementById("cfg_font_family").value;
  nextSettings.font_weight = Number(document.getElementById("cfg_font_weight").value) || 400;
  nextSettings.unique_theme = getDraftUniqueTheme();
  nextSettings.video_dim = Math.min(0.95, Math.max(0, Number(document.getElementById("cfg_video_dim").value) / 100));
  nextSettings.video_scale = Math.min(1.5, Math.max(0.6, Number(document.getElementById("cfg_video_scale").value) / 100));

  const sliderIdx = Number(document.getElementById("cfg_reasoning_slider").value);
  nextSettings.reasoning_level = (REASONING_STEPS[sliderIdx] || REASONING_STEPS[2]).id;

  const rawTemp = Number(document.getElementById("cfg_temperature").value);
  nextSettings.temperature = Number.isFinite(rawTemp) ? Math.min(1.5, Math.max(0, rawTemp)) : 0.35;

  const picked = [];
  document.querySelectorAll("#fightersChecklist input[type='checkbox']:checked").forEach((c) => picked.push(c.value));
  nextSettings.battle_fighters = picked;
  if (!nextSettings.enable_battle) nextSettings.battle_active = false;
  if (!nextSettings.enable_swarm) nextSettings.swarm_active = false;
  if (!nextSettings.enable_canvas) toggleCanvasPanel(false, nextSettings, setHint);
  if (!nextSettings.enable_profile_switch) nextSettings.chat_profile = "everyday";

  appState.settings = nextSettings;
  applyTheme(nextSettings.theme);
  applyFontFamily(nextSettings.font_family);
  updateTopPills();
  renderMacroBar();
  renderSlashPopup();
  renderTerminal();
  await persistState();
  closeSettingsModal();
  setHint("Настройки применены и сохранены");
}

function renderModalTabs() {
  const box = document.getElementById("modalProviderTabs");
  if (!box) return;
  box.innerHTML = "";
  appState.providers.forEach((p) => {
    const btn = document.createElement("button");
    btn.className = "prov-tab" + (p.id === modalEditId ? " active" : "");
    btn.textContent = p.name;
    btn.addEventListener("click", () => {
      modalEditId = p.id;
      renderModalTabs();
      loadProviderIntoForm(p.id);
    });
    box.appendChild(btn);
  });
  const addBtn = document.createElement("button");
  addBtn.className = "prov-tab" + (modalEditId === "__new__" ? " active" : "");
  addBtn.textContent = "+ New API";
  addBtn.addEventListener("click", () => {
    modalEditId = "__new__";
    renderModalTabs();
    document.getElementById("editProvName").value = "";
    document.getElementById("editProvUrl").value = "";
    document.getElementById("editProvKey").value = "";
    document.getElementById("editProvModels").value = "";
  });
  box.appendChild(addBtn);
}

function loadProviderIntoForm(id) {
  const p = appState.providers.find((x) => x.id === id);
  if (!p) return;
  document.getElementById("editProvName").value = p.name || "";
  document.getElementById("editProvUrl").value = p.base_url || "";
  document.getElementById("editProvKey").value = p.api_key || "";
  document.getElementById("editProvModels").value = (p.models || []).join("\n");
}

async function saveProviderModal() {
  const name = document.getElementById("editProvName").value.trim() || "Custom API";
  const urlInput = document.getElementById("editProvUrl");
  const base_url = urlInput.value.trim().replace(/\/+$/, "");
  const api_key = document.getElementById("editProvKey").value.trim();
  const models = document.getElementById("editProvModels").value.split("\n").map((s) => s.trim()).filter(Boolean);
  if (!base_url) {
    urlInput.focus();
    setHint("Укажи Base URL провайдера");
    return;
  }

  if (modalEditId === "__new__") {
    const newId = "prov_" + Date.now();
    appState.providers.push({
      id: newId,
      name,
      base_url,
      api_key,
      selected_model: models[0] || "gpt-4o",
      models: models.length ? models : ["gpt-4o"]
    });
    appState.active_provider_id = newId;
  } else {
    const p = appState.providers.find((x) => x.id === modalEditId);
    if (p) {
      p.name = name;
      p.base_url = base_url;
      p.api_key = api_key;
      if (models.length) {
        p.models = models;
        if (!models.includes(p.selected_model)) p.selected_model = models[0];
      }
      appState.active_provider_id = p.id;
    }
  }
  renderSelectors();
  renderTerminal();
  await persistState();
  setHint("API-провайдер сохранён");
}

async function deleteEditingProvider() {
  if (modalEditId === "__new__" || appState.providers.length <= 1) return;
  appState.providers = appState.providers.filter((p) => p.id !== modalEditId);
  appState.active_provider_id = appState.providers[0].id;
  modalEditId = appState.active_provider_id;
  renderModalTabs();
  loadProviderIntoForm(modalEditId);
  renderSelectors();
  renderTerminal();
  await persistState();
  setHint("Провайдер удалён");
}

function compressImage(file) {
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = (e) => {
      const img = new Image();
      img.onload = () => {
        const MAX_DIM = 1440;
        let w = img.width;
        let h = img.height;
        if (w > MAX_DIM || h > MAX_DIM) {
          if (w > h) {
            h = Math.round((h * MAX_DIM) / w);
            w = MAX_DIM;
          } else {
            w = Math.round((w * MAX_DIM) / h);
            h = MAX_DIM;
          }
        }
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        canvas.getContext("2d").drawImage(img, 0, 0, w, h);
        resolve(canvas.toDataURL("image/jpeg", 0.82));
      };
      img.src = e.target.result;
    };
    reader.readAsDataURL(file);
  });
}

async function handleFiles(fileList) {
  for (const file of fileList) {
    if (file.type && file.type.startsWith("image/")) {
      pendingImages.push(await compressImage(file));
    }
  }
  const fi = document.getElementById("fileInput");
  if (fi) fi.value = "";
  renderPendingImages();
}

function renderPendingImages() {
  const strip = document.getElementById("pendingStrip");
  if (!strip) return;
  strip.innerHTML = "";
  pendingImages.forEach((src, idx) => {
    const card = document.createElement("div");
    card.className = "thumb-card";
    const img = document.createElement("img");
    img.src = src;
    img.alt = "attachment";
    const btn = document.createElement("button");
    btn.className = "thumb-remove";
    btn.textContent = "×";
    btn.addEventListener("click", () => {
      pendingImages.splice(idx, 1);
      renderPendingImages();
    });
    card.appendChild(img);
    card.appendChild(btn);
    strip.appendChild(card);
  });
}

function openLightbox(src) {
  if (!src) return;
  document.getElementById("lightboxImg").src = src;
  document.getElementById("lightbox").classList.add("open");
}

function createNewChat(save = true) {
  if (isGenerating) return;
  const id = "chat_" + Date.now();
  appState.chats.unshift({ id, title: "new session", hasUntrustedWeb: false, messages: [] });
  currentChatId = id;
  pendingImages = [];
  renderPendingImages();
  renderChatList();
  renderTerminal();
  if (save) persistFullState();
}

function deleteChat(e, id) {
  e.stopPropagation();
  if (isGenerating) return;
  const targetChat = appState.chats.find((c) => c.id === id);
  const title = (targetChat && targetChat.title) ? targetChat.title : "session";
  if (!confirm(`Удалить чат «${title}»?`)) return;
  appState.chats = appState.chats.filter((c) => c.id !== id);
  if (currentChatId === id) {
    if (appState.chats.length > 0) currentChatId = appState.chats[0].id;
    else createNewChat(false);
  }
  renderChatList();
  renderTerminal();
  persistFullState();
}

function renderChatList() {
  const box = document.getElementById("chatList");
  if (!box) return;
  const query = (document.getElementById("chatSearch")?.value || "").toLowerCase().trim();
  box.innerHTML = "";
  appState.chats
    .filter((c) => !query || (c.title || "").toLowerCase().includes(query))
    .forEach((chat) => {
      const div = document.createElement("div");
      div.className = "chat-item" + (chat.id === currentChatId ? " active" : "");
      div.addEventListener("click", () => {
        if (!isGenerating) {
          currentChatId = chat.id;
          renderChatList();
          renderTerminal();
        }
      });
      const span = document.createElement("span");
      span.className = "chat-item-title";
      span.textContent = chat.title || "session";
      const btn = document.createElement("button");
      btn.className = "del-chat";
      btn.textContent = "×";
      btn.addEventListener("click", (e) => deleteChat(e, chat.id));
      div.appendChild(span);
      div.appendChild(btn);
      box.appendChild(div);
    });
}

async function openExternalLink(el) {
  const url = el.getAttribute("data-href") || "";
  if (!url) return;
  await fetch("/api/open_url", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ url })
  });
}

function fallbackCopyText(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); } catch (e) {}
  document.body.removeChild(ta);
}

function copyMessageText(text, btn) {
  const val = String(text || "");
  if (!val) return;
  const markCopied = () => {
    if (!btn) return;
    btn.textContent = "copied!";
    btn.classList.add("copied");
    setTimeout(() => {
      btn.textContent = "copy";
      btn.classList.remove("copied");
    }, 1200);
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(val).then(markCopied).catch(() => {
      fallbackCopyText(val);
      markCopied();
    });
  } else {
    fallbackCopyText(val);
    markCopied();
  }
}

function copyCode(btn) {
  const code = btn.closest(".code-block")?.querySelector("code")?.textContent || "";
  copyMessageText(code, btn);
}

async function runCodeBlock(btn) {
  const block = btn.closest(".code-block");
  if (!block) return;
  const code = block.querySelector("code")?.textContent || "";
  btn.disabled = true;
  btn.textContent = "выполняется...";
  let outBox = block.querySelector(".code-run-output");
  if (!outBox) {
    outBox = document.createElement("div");
    outBox.className = "code-run-output";
    block.appendChild(outBox);
  }
  outBox.textContent = "Запуск Python...";
  try {
    const res = await fetch("/api/run_python", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ code })
    });
    const data = await res.json();
    outBox.className = "code-run-output" + (data.ok ? "" : " err");
    outBox.textContent = data.output || "(Готово)";
  } catch (e) {
    outBox.className = "code-run-output err";
    outBox.textContent = "Ошибка: " + e.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "▶ Запустить";
  }
}

async function rollbackBackup(btn) {
  const backupPath = btn.getAttribute("data-backup") || "";
  btn.disabled = true;
  btn.textContent = "откат...";
  try {
    const res = await fetch("/api/restore", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ backup_path: backupPath })
    });
    const data = await res.json();
    if (data.ok) {
      btn.textContent = "✓ откачено";
      setHint("Файл восстановлен из бэкапа");
    } else {
      btn.textContent = "ошибка";
      alert(data.error || "Ошибка отката");
    }
  } catch (e) {
    btn.textContent = "ошибка";
  }
}

function formatToolSummary(tool, args) {
  if (tool === "powershell") return args.command || "";
  if (tool === "edit_file") return `${args.path || ""}\n--- заменить ---\n${args.old_text || ""}\n--- на ---\n${args.new_text || ""}`;
  if (tool === "write_file") return `${args.path || ""}\n--- содержание (${(args.content || "").length} симв.) ---\n${args.content || ""}`;
  if (tool === "screenshot") return "Снимок текущего экрана Windows";
  if (tool === "fetch_url") return args.url || "";
  if (tool === "search_index") return `Папка: ${args.folder || getProjectsDir()} | Запрос: ${args.query || ""}`;
  return JSON.stringify(args, null, 2);
}

function renderToolCardHTML(t) {
  const s = appState.settings || {};
  const statusCls = t.status === "ok" ? "ok" : (t.status === "err" || t.status === "denied" ? "err" : "ask");
  const statusText = {
    ask: "ожидает разрешения",
    running: "выполняется...",
    ok: "выполнено",
    err: "ошибка",
    denied: "отклонено"
  }[t.status] || t.status;

  const titleLabel = {
    powershell: "PowerShell",
    edit_file: "Edit File",
    write_file: "Write File",
    read_file: "Read File",
    list_dir: "List Directory",
    screenshot: "Screen Capture",
    fetch_url: "Web Fetch",
    gui_input: "GUI Mouse/Key",
    save_memory: "Memory Save",
    open_canvas: "Live Canvas",
    create_project: "Create Project Folder",
    read_doc: "Document/Archive",
    search_index: "Smart Index Search"
  }[t.tool] || t.tool;

  let rollbackHtml = "";
  if (t.backup_path && t.status === "ok" && s.enable_backups !== false) {
    rollbackHtml = `<button class="btn-rollback" data-action="rollback-backup" data-backup="${escapeHtml(t.backup_path)}">↩ Откатить</button>`;
  }

  let permHtml = "";
  if (t.status === "ask") {
    const webGuard = appState.access_mode === "full" && Boolean(getActiveChat()?.hasUntrustedWeb);
    const qText = webGuard
      ? "Разрешить действие? (🛡 чат читал интернет — включено подтверждение)"
      : "Разрешить действие?";
    permHtml = `<div class="perm-prompt"><span class="perm-q">${qText}</span><div class="perm-btns"><button class="btn-allow" data-action="perm-allow">Разрешить (Enter)</button><button class="btn-deny" data-action="perm-deny">Отклонить (Esc)</button></div></div>`;
  }

  const shotHtml = t.screenshot_url ? `<img class="tool-shot-preview" src="${t.screenshot_url}" alt="screenshot" data-action="open-lightbox" />` : "";
  const outHtml = t.output ? `<details class="tool-out" ${t.status === "err" ? "open" : ""}><summary>Вывод инструмента</summary><pre>${escapeHtml(t.output)}</pre></details>` : "";

  return `<div class="tool-card ${statusCls}"><div class="tool-head"><div class="tool-title"><span>⚡ ${escapeHtml(titleLabel)}</span></div><div class="tool-actions-right">${rollbackHtml}<span class="tool-badge ${statusCls}">${statusText}</span></div></div><div class="tool-cmd">${escapeHtml(formatToolSummary(t.tool, t.args || {}))}</div>${shotHtml}${permHtml}${outHtml}</div>`;
}

function renderToolActionsListHTML(actions) {
  if (!Array.isArray(actions) || actions.length === 0) return "";
  return actions.map((a) => renderToolCardHTML(a)).join("");
}

function renderBattleHTML(battleData, msgIndex) {
  const s = appState.settings || {};
  const fighters = battleData.fighters || [];
  const cardsHtml = fighters.map((f, idx) => {
    const isWin = battleData.winnerIndex === idx;
    const thinkHtml = f.reasoning ? `<details class="thinking-box"><summary>${buildThinkingSummaryHTML(false)}</summary><pre>${escapeHtml(f.reasoning)}</pre></details>` : "";
    const bodyHtml = f.error ? `<div class="error-banner">${escapeHtml(f.error)}</div>` : formatMarkdown(f.content || "", s);
    return `<div class="fighter-card ${isWin ? "winner" : ""}"><div class="fighter-head"><span class="fighter-name">⚔️ ${escapeHtml(f.shortModel)}</span><span class="fighter-meta">${escapeHtml(f.meta || "")}</span></div><div class="fighter-body">${thinkHtml}<div class="md-body">${bodyHtml}</div></div><div class="fighter-foot"><span style="font-size:10.5px;color:var(--text-muted);">${escapeHtml(f.provName)}</span><button class="pick-winner-btn" data-action="pick-battle-winner" data-msg-index="${msgIndex}" data-fighter-index="${idx}">${isWin ? "🏆 Выбран" : "🏆 Выбрать ответом"}</button></div></div>`;
  }).join("");
  const judgeHtml = battleData.judgeText ? `<div class="judge-box"><div class="judge-head">⚖️ Вердикт судьи (${escapeHtml(battleData.judgeModel || "Main")})</div><div class="md-body">${formatMarkdown(battleData.judgeText, s)}</div></div>` : "";
  return `<div class="battle-wrap"><div class="battle-banner"><span>⚔️ БИТВА НЕЙРОСЕТЕЙ · ${fighters.length} участника</span></div><div class="fighters-grid">${cardsHtml}</div>${judgeHtml}</div>`;
}

async function selectBattleWinner(msgIndex, fighterIdx) {
  const chat = getActiveChat();
  if (!chat || !chat.messages[msgIndex] || !chat.messages[msgIndex].battle) return;
  const msg = chat.messages[msgIndex];
  const fighter = msg.battle.fighters[fighterIdx];
  if (!fighter) return;
  msg.battle.winnerIndex = fighterIdx;
  msg.content = fighter.content || "";
  renderTerminal();
  await persistChat(chat);
}

function renderTerminal() {
  const scroll = document.getElementById("terminalScroll");
  if (!scroll) return;
  const chat = getActiveChat();
  const prov = getActiveProvider();
  const shortModel = prov && prov.selected_model ? prov.selected_model.split("/").pop() : "none";
  const provName = prov ? prov.name : "API";

  scroll.innerHTML = `<div class="cli-banner"><div class="mascot-wrap idle" id="mascotWrap" title="Кликни по Касперу!" data-action="poke-mascot"><img id="bannerMascot" class="pixel-img" src="${getActiveMascotSrc()}" alt="Kasper" /><div class="mascot-blink"></div><div class="mascot-glasses"></div><div class="mascot-sparkle">✦</div><div class="mascot-zzz">Zzz</div></div><div class="cli-banner-info"><div class="cli-title-row"><span class="cli-name">Kasper Code</span><span class="cli-ver">v4.2 · Hardened Modular Agent</span></div><div class="cli-sub"><span class="hl">${escapeHtml(shortModel)}</span> · ${escapeHtml(provName)} API</div><div class="cli-cwd" title="Папка проектов Каспера">📁 ${escapeHtml(getProjectsDir())}</div></div><button type="button" class="mini-expand-btn" title="Вернуть полное окно" data-action="mini-expand">⤢ Полное</button></div>`;
  applyMascotZoom(chatFontSize / 13.5);
  setMascotState("idle");
  if (!chat) return;
  chat.messages.forEach((m, idx) => {
    if (m.role !== "tool_feedback") appendEntryDOM(m, false, idx);
  });
  scroll.scrollTop = scroll.scrollHeight;
}

function appendEntryDOM(m, isLive = false, msgIndex = -1) {
  const s = appState.settings || {};
  const scroll = document.getElementById("terminalScroll");
  const wrap = document.createElement("div");
  if (m.role === "user") {
    wrap.className = "entry user-entry";
    const line = document.createElement("div");
    line.className = "user-line";
    line.innerHTML = `<span class="user-chevron">&gt;</span><div class="user-text"></div><button type="button" class="msg-copy-btn" title="Копировать запрос">copy</button>`;
    line.querySelector(".user-text").textContent = m.content;
    const uCopyBtn = line.querySelector(".msg-copy-btn");
    if (m.content) {
      uCopyBtn.addEventListener("click", () => copyMessageText(m.content, uCopyBtn));
    } else {
      uCopyBtn.style.display = "none";
    }
    wrap.appendChild(line);
    if (m.images && m.images.length > 0) {
      const imgRow = document.createElement("div");
      imgRow.className = "entry-images";
      m.images.forEach((src) => {
        const img = document.createElement("img");
        img.src = src;
        img.alt = "image";
        img.addEventListener("click", () => openLightbox(img.src));
        imgRow.appendChild(img);
      });
      wrap.appendChild(imgRow);
    }
  } else {
    wrap.className = "entry assistant-entry";
    const stageBadge = m.swarmLabel ? `<div class="swarm-stage-tag">${escapeHtml(m.swarmLabel)}</div>` : "";
    wrap.innerHTML = `<div class="assistant-row"><span class="bullet-dot ${isLive ? "pulse" : ""}">●</span><div class="assistant-content">${stageBadge}<div class="thinking-slot"></div><div class="md-body"></div><div class="tool-slot"></div></div><button type="button" class="msg-copy-btn" title="Копировать ответ">copy</button></div><div class="cooked-line"></div>`;
    const aCopyBtn = wrap.querySelector(".msg-copy-btn");
    const readyText = m.content || m.error || "";
    if (!isLive && readyText) {
      aCopyBtn.addEventListener("click", () => copyMessageText(readyText, aCopyBtn));
    } else {
      aCopyBtn.style.display = "none";
    }
    if (m.battle) {
      wrap.querySelector(".md-body").innerHTML = renderBattleHTML(m.battle, msgIndex);
    } else {
      if (m.reasoning) {
        wrap.querySelector(".thinking-slot").innerHTML = `<details class="thinking-box"><summary>${buildThinkingSummaryHTML(isLive)}</summary><pre>${escapeHtml(m.reasoning)}</pre></details>`;
      } else if (isLive && (s.reasoning_level || "medium") !== "off") {
        wrap.querySelector(".thinking-slot").innerHTML = `<details class="thinking-box" open><summary>${buildThinkingSummaryHTML(true)}</summary><pre></pre></details>`;
      }
      if (m.error) {
        wrap.querySelector(".md-body").innerHTML = `<div class="error-banner">${escapeHtml(m.error)}</div>`;
      } else if (m.content) {
        wrap.querySelector(".md-body").innerHTML = formatMarkdown(m.content, s);
      }
    }
    if (Array.isArray(m.toolActions) && m.toolActions.length > 0) {
      wrap.querySelector(".tool-slot").innerHTML = renderToolActionsListHTML(m.toolActions);
    } else if (m.toolAction) {
      wrap.querySelector(".tool-slot").innerHTML = renderToolCardHTML(m.toolAction);
    }
    if (m.meta && s.enable_tok_stats !== false) {
      wrap.querySelector(".cooked-line").innerHTML = `<span class="cooked-star">*</span> <span>${escapeHtml(m.meta)}</span>`;
    }
  }
  scroll.appendChild(wrap);
  scroll.scrollTop = scroll.scrollHeight;
  return wrap;
}

function setRunningUI(running) {
  isGenerating = running;
  const btn = document.getElementById("runBtn");
  if (btn) {
    btn.textContent = running ? "Stop" : "Run";
    btn.classList.toggle("stop", running);
  }
  if (running) {
    setMascotState("thinking");
  } else {
    document.querySelectorAll(".mini-kasper-dancer").forEach((el) => el.classList.add("paused"));
    setMascotState("happy");
    setTimeout(() => {
      if (!isGenerating) resetIdleTimer();
    }, 1250);
  }
}

function resolvePermission(allowed) {
  if (pendingPermissionResolver) {
    const fn = pendingPermissionResolver;
    pendingPermissionResolver = null;
    fn(allowed);
  }
}

function askUserPermission() {
  return new Promise((resolve) => {
    pendingPermissionResolver = resolve;
  });
}

function handleRunOrStop() {
  if (isGenerating) {
    resolvePermission(false);
    if (abortController) abortController.abort();
    return;
  }
  sendMessage();
}

function getAllSlashCommands() {
  const s = appState.settings || {};
  const list = [...SLASH_COMMANDS];
  if (s.enable_plugins !== false) {
    installedPlugins.filter((p) => p.enabled).forEach((p) => {
      (p.commands || []).forEach((c) => {
        if (c.cmd && !list.some((x) => x.cmd === c.cmd)) {
          list.push({ cmd: c.cmd, desc: `[Claude] ${c.description}`, key: null, template: c.template });
        }
      });
    });
  }
  return list;
}

function getFilteredSlash(val) {
  const s = appState.settings || {};
  if (s.enable_slash === false || !val.startsWith("/") || val.includes(" ")) return [];
  const token = val.split(/\s+/)[0].toLowerCase();
  return getAllSlashCommands().filter((c) => {
    if (c.key && s[c.key] === false) return false;
    return c.cmd.startsWith(token);
  });
}

function renderSlashPopup() {
  const popup = document.getElementById("slashPopup");
  const input = document.getElementById("promptInput");
  if (!popup || !input) return;
  const list = getFilteredSlash(input.value);
  if (!list.length) {
    popup.classList.remove("open");
    popup.innerHTML = "";
    return;
  }
  if (slashSelectedIndex >= list.length) slashSelectedIndex = 0;
  popup.innerHTML = "";
  list.forEach((item, idx) => {
    const row = document.createElement("div");
    row.className = "slash-item" + (idx === slashSelectedIndex ? " selected" : "");
    row.innerHTML = `<span class="slash-cmd">${escapeHtml(item.cmd)}</span><span class="slash-desc">${escapeHtml(item.desc)}</span>`;
    row.addEventListener("click", () => applySlashChoice(item.cmd));
    popup.appendChild(row);
  });
  popup.classList.add("open");
}

async function applySlashChoice(cmd) {
  const input = document.getElementById("promptInput");
  document.getElementById("slashPopup")?.classList.remove("open");
  if (cmd === "/settings") { input.value = ""; openSettingsModal("ui"); return; }
  if (cmd === "/clear") {
    input.value = "";
    const chat = getActiveChat();
    if (chat) {
      chat.messages = [];
      chat.title = "new session";
      chat.hasUntrustedWeb = false;
      renderChatList();
      renderTerminal();
      await persistChat(chat);
    }
    return;
  }
  if (cmd === "/export") { input.value = ""; await exportCurrentChat(); return; }
  if (cmd === "/memory") {
    input.value = "";
    const res = await fetch("/api/memory", { headers: { "X-Kasper-Token": SESSION_TOKEN } });
    const data = await res.json();
    appendEntryDOM({ role: "assistant", content: data.text ? `**MEMORY.md:**\n\n${data.text}` : "Память пуста.", meta: "memory" });
    return;
  }
  input.value = cmd + " ";
  input.focus();
}

async function exportCurrentChat() {
  const chat = getActiveChat();
  if (!chat || !chat.messages.length) return;
  const res = await fetch("/api/export", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ chat })
  });
  const data = await res.json();
  if (data.ok) setHint("Сохранено: " + data.path);
}

async function streamSingleModel({ prov, model, apiMessages, signal, useTools = false, toolChoice = "auto", onReasoning, onContent, onError }) {
  const s = appState.settings || {};
  const meta = { finishReason: "", sawDone: false, toolCallTruncated: false, nativeToolCalls: [] };
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: apiHeaders(),
    signal,
    body: JSON.stringify({
      base_url: prov.base_url,
      api_key: prov.api_key,
      model,
      messages: apiMessages,
      use_tools: !!useTools,
      tool_choice: toolChoice || "auto",
      temperature: getTempValue(),
      reasoning_level: s.reasoning_level || "medium"
    })
  });

  if (!res.ok || !res.body) {
    const errBody = await res.text().catch(() => `HTTP ${res.status}`);
    onError(errBody || `HTTP ${res.status}`);
    return meta;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processEventBlock = (block) => {
    for (const rawLine of block.split("\n")) {
      if (!rawLine.startsWith("data: ")) continue;
      try {
        const payload = JSON.parse(rawLine.slice(6));
        if (payload.error) {
          onError(payload.error);
          return true;
        }
        if (Array.isArray(payload.tool_calls) && payload.tool_calls.length > 0) {
          meta.nativeToolCalls.push(...payload.tool_calls);
        }
        if (payload.done) {
          meta.finishReason = String(payload.finish_reason || "");
          meta.sawDone = !!payload.saw_done;
          meta.toolCallTruncated = !!payload.tool_call_truncated;
        }
        if (payload.reasoning) onReasoning(payload.reasoning);
        if (payload.content) onContent(payload.content);
      } catch (e) {}
    }
    return false;
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      buffer += decoder.decode();
      if (buffer.trim()) processEventBlock(buffer.replace(/\r\n/g, "\n"));
      break;
    }
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() || "";
    for (const block of blocks) {
      if (processEventBlock(block)) return meta;
    }
  }
  return meta;
}

async function runBattleArena(chat, memText) {
  const s = appState.settings || {};
  const activeProv = getActiveProvider();
  const rawList = s.battle_fighters && s.battle_fighters.length ? s.battle_fighters : [];
  const fighters = [];
  rawList.forEach((entry) => {
    const [pid, mid] = entry.split("::");
    const p = appState.providers.find((x) => x.id === pid);
    if (p && mid) {
      fighters.push({ prov: p, model: mid, shortModel: mid.split("/").pop(), provName: p.name });
    }
  });
  if (fighters.length < 2 && activeProv) {
    (activeProv.models || []).slice(0, 3).forEach((m) => {
      fighters.push({ prov: activeProv, model: m, shortModel: m.split("/").pop(), provName: activeProv.name });
    });
  }

  const liveWrap = appendEntryDOM({ role: "assistant", content: "" }, true);
  const bodyEl = liveWrap.querySelector(".md-body");
  const dotEl = liveWrap.querySelector(".bullet-dot");
  const cookedEl = liveWrap.querySelector(".cooked-line");
  const startTime = performance.now();
  abortController = new AbortController();

  const baseMessages = [{ role: "system", content: buildSystemPrompt(memText, true) }];
  const battleImgIndices = [];
  chat.messages.forEach((m, idx) => {
    if (m.role === "user" && Array.isArray(m.images) && m.images.length > 0) battleImgIndices.push(idx);
  });
  const keepBattleImgs = new Set(battleImgIndices.slice(-2));
  chat.messages.forEach((m, idx) => {
    if (m.role === "tool_feedback" || m.error) return;
    const imgs = (m.role === "user" && keepBattleImgs.has(idx)) ? (m.images || []) : [];
    if (imgs.length > 0) {
      const parts = [];
      if (m.content) parts.push({ type: "text", text: m.content });
      imgs.forEach((url) => parts.push({ type: "image_url", image_url: { url } }));
      baseMessages.push({ role: "user", content: parts });
    } else if (m.content) {
      baseMessages.push({ role: m.role, content: m.content });
    }
  });

  const battleState = {
    fighters: fighters.map((f) => ({
      shortModel: f.shortModel,
      provName: f.provName,
      content: "",
      reasoning: "",
      error: "",
      meta: "⏳..."
    })),
    judgeText: "",
    judgeModel: activeProv.selected_model.split("/").pop(),
    winnerIndex: -1
  };

  let battleRenderTimer = null;
  const renderLiveNow = () => {
    if (battleRenderTimer) {
      clearTimeout(battleRenderTimer);
      battleRenderTimer = null;
    }
    const prevScrolls = Array.from(bodyEl.querySelectorAll(".fighter-body")).map((el) => ({
      top: el.scrollTop,
      atBottom: (el.scrollHeight - el.scrollTop - el.clientHeight) < 28
    }));
    const sc = document.getElementById("terminalScroll");
    const scAtBottom = sc ? (sc.scrollHeight - sc.scrollTop - sc.clientHeight) < 60 : true;
    bodyEl.innerHTML = renderBattleHTML(battleState, chat.messages.length);
    bodyEl.querySelectorAll(".fighter-body").forEach((el, i) => {
      const prev = prevScrolls[i];
      if (!prev || prev.atBottom) el.scrollTop = el.scrollHeight;
      else el.scrollTop = prev.top;
    });
    if (sc && scAtBottom) sc.scrollTop = sc.scrollHeight;
  };
  const renderLive = () => {
    if (battleRenderTimer) return;
    battleRenderTimer = setTimeout(renderLiveNow, 55);
  };
  renderLiveNow();

  await Promise.all(fighters.map(async (f, idx) => {
    const fStart = performance.now();
    try {
      await streamSingleModel({
        prov: f.prov,
        model: f.model,
        apiMessages: baseMessages,
        signal: abortController.signal,
        onReasoning: (c) => { battleState.fighters[idx].reasoning += c; renderLive(); },
        onContent: (c) => { battleState.fighters[idx].content += c; renderLive(); },
        onError: (err) => { battleState.fighters[idx].error = err; battleState.fighters[idx].meta = "err"; renderLive(); }
      });
      if (!battleState.fighters[idx].error) {
        battleState.fighters[idx].meta = `✓ ${((performance.now() - fStart) / 1000).toFixed(1)}s`;
        renderLive();
      }
    } catch (e) {
      battleState.fighters[idx].error = e.message;
      battleState.fighters[idx].meta = "stop";
      renderLive();
    }
  }));

  const valid = battleState.fighters.filter((f) => f.content && !f.error);
  if (s.battle_judge && valid.length >= 1 && !abortController.signal.aborted) {
    const lastQ = chat.messages[chat.messages.length - 1].content;
    const dump = battleState.fighters.map((f, i) => `Боец #${i + 1} (${f.shortModel}):\n${f.error || f.content}`).join("\n\n");
    try {
      await streamSingleModel({
        prov: activeProv,
        model: activeProv.selected_model,
        signal: abortController.signal,
        apiMessages: [
          { role: "system", content: "Ты — Судья в Битве ИИ. Сравни ответы, назови лучшего и дай итоговый верный ответ на русском." },
          { role: "user", content: `Вопрос:\n${lastQ}\n\nОтветы:\n${dump}` }
        ],
        onReasoning: () => {},
        onContent: (c) => { battleState.judgeText += c; renderLive(); },
        onError: (err) => { battleState.judgeText = "Ошибка судьи: " + err; renderLive(); }
      });
    } catch (e) {}
  }

  renderLiveNow();
  dotEl.classList.remove("pulse");
  const battleCopyText = battleState.judgeText || (valid[0] ? valid[0].content : "");
  const battleCopyBtn = liveWrap.querySelector(".msg-copy-btn");
  if (battleCopyBtn && battleCopyText) {
    battleCopyBtn.style.display = "";
    battleCopyBtn.addEventListener("click", () => copyMessageText(battleCopyText, battleCopyBtn));
  }
  const metaLine = `Battle ${Math.max(1, Math.round((performance.now() - startTime) / 1000))}s · done ${nowHHMM()}`;
  if (s.enable_tok_stats !== false) {
    cookedEl.innerHTML = `<span class="cooked-star">*</span> <span>${escapeHtml(metaLine)}</span>`;
  }
  chat.messages.push({
    role: "assistant",
    content: battleCopyText,
    battle: battleState,
    meta: metaLine
  });
  await persistChat(chat);
  playDoneChime(false);
}

async function sendMessage() {
  const input = document.getElementById("promptInput");
  document.getElementById("slashPopup")?.classList.remove("open");
  let text = input.value.trim();
  const imagesToSend = [...pendingImages];
  if (!text && imagesToSend.length === 0) return;

  resetIdleTimer();
  const s = appState.settings || {};

  if (s.enable_slash !== false && text.startsWith("/")) {
    const parts = text.split(/\s+/);
    const cmd = parts[0].toLowerCase();
    const rest = parts.slice(1).join(" ").trim();
    if (cmd === "/settings") { input.value = ""; openSettingsModal("ui"); return; }
    if (cmd === "/clear") { input.value = ""; await applySlashChoice("/clear"); return; }
    if (cmd === "/export") { input.value = ""; await exportCurrentChat(); return; }
    if (cmd === "/memory" && s.enable_memory !== false) { input.value = ""; await applySlashChoice("/memory"); return; }
    if (cmd === "/sys") {
      text = "Проверь нагрузку CPU, GPU, ОЗУ и диски и выведи топ-5 процессов.";
    } else if (cmd === "/index" && s.enable_smart_index !== false) {
      const iRes = await fetch("/api/index_search", {
        method: "POST",
        headers: apiHeaders(),
        body: JSON.stringify({ folder: getProjectsDir(), query: rest })
      });
      const iData = await iRes.json();
      input.value = "";
      appendEntryDOM({ role: "assistant", content: iData.output || "Готово", meta: "index" });
      return;
    } else if (cmd === "/screen" && s.enable_screenshot !== false) {
      const sRes = await fetch("/api/screenshot", { method: "POST", headers: apiHeaders() });
      const sData = await sRes.json();
      if (sData.ok && sData.image) {
        imagesToSend.push(sData.image);
        text = rest || "Что на экране?";
      } else {
        setHint("Ошибка скриншота");
        return;
      }
    } else if (cmd === "/circle" && s.enable_circle_search !== false) {
      input.value = "";
      await triggerCircleSearch(rest || "Что выделено на экране? Объясни или помоги с этим.");
      return;
    } else {
      const customCmd = getAllSlashCommands().find((c) => c.cmd === cmd && c.template);
      if (customCmd) {
        text = customCmd.template.includes("$ARGUMENTS")
          ? customCmd.template.replace(/\$ARGUMENTS/g, rest)
          : (rest ? `${customCmd.template}\n\nЗапрос пользователя:\n${rest}` : customCmd.template);
      }
    }
  }

  if (s.enable_clipboard_tag !== false && /@clip\b/i.test(text)) {
    try {
      const cRes = await fetch("/api/clipboard", { headers: { "X-Kasper-Token": SESSION_TOKEN } });
      const cData = await cRes.json();
      text = text.replace(/@clip\b/gi, `\n\`\`\`\n${cData.text || "(пусто)"}\n\`\`\`\n`);
    } catch (e) {}
  }

  if (/@folder\s+([^\s]+)/i.test(text)) {
    const m = text.match(/@folder\s+([^\s]+)/i);
    if (m) {
      const fRes = await fetch("/api/folder", {
        method: "POST",
        headers: apiHeaders(),
        body: JSON.stringify({ path: m[1] })
      });
      const fData = await fRes.json();
      text = text.replace(m[0], `\n\`\`\`\n${fData.tree || ""}\n\`\`\`\n`);
    }
  }

  const prov = getActiveProvider();
  if (!prov || !prov.base_url) {
    openSettingsModal("api");
    return;
  }

  const chat = getActiveChat();
  if (!chat.messages.length) {
    chat.title = text.slice(0, 30) + (text.length > 30 ? "…" : "");
    renderChatList();
  }

  const userMsg = { role: "user", content: text || "Опиши изображение", images: imagesToSend };
  chat.messages.push(userMsg);
  input.value = "";
  input.style.height = "23px";
  pendingImages = [];
  renderPendingImages();
  appendEntryDOM(userMsg);
  setRunningUI(true);

  let memText = "";
  if (s.enable_memory !== false) {
    try {
      const mr = await fetch("/api/memory", { headers: { "X-Kasper-Token": SESSION_TOKEN } });
      memText = (await mr.json()).text || "";
    } catch (e) {}
  }

  if (s.enable_battle && s.battle_active) {
    try {
      await runBattleArena(chat, memText);
    } finally {
      setRunningUI(false);
    }
    return;
  }

  const swarmStages = (s.enable_swarm && s.swarm_active)
    ? [
        { role: "architect", label: "🐝 Этап 1/3 · Архитектор", directive: "Сейчас этап АРХИТЕКТОРА: составь краткий и точный план реализации и проверки для задачи пользователя." },
        { role: "coder", label: "🐝 Этап 2/3 · Кодер", directive: "Сейчас этап КОДЕРА: выполни составленный план и создай/обнови нужный код через инструменты." },
        { role: "tester", label: "🐝 Этап 3/3 · Тестировщик", directive: "Сейчас этап ТЕСТИРОВЩИКА: проверь результат выполнения и дай финальный отчёт пользователю." }
      ]
    : [{ role: "", label: "", directive: "" }];

  let aborted = false;

  const pushMergedApiMessage = (list, role, textPart, imgs = []) => {
    const safeText = String(textPart || "");
    const safeImgs = Array.isArray(imgs) ? imgs.filter(Boolean) : [];
    if (!safeText && !safeImgs.length) return;
    const prev = list.length > 0 ? list[list.length - 1] : null;
    if (prev && prev.role === role) {
      if (Array.isArray(prev.content)) {
        if (safeText) prev.content.push({ type: "text", text: safeText });
        safeImgs.forEach((url) => prev.content.push({ type: "image_url", image_url: { url } }));
      } else if (safeImgs.length > 0) {
        const parts = [];
        if (prev.content) parts.push({ type: "text", text: prev.content });
        if (safeText) parts.push({ type: "text", text: safeText });
        safeImgs.forEach((url) => parts.push({ type: "image_url", image_url: { url } }));
        prev.content = parts;
      } else {
        prev.content = prev.content ? (prev.content + "\n\n" + safeText) : safeText;
      }
      return;
    }
    if (safeImgs.length > 0) {
      const parts = [];
      if (safeText) parts.push({ type: "text", text: safeText });
      safeImgs.forEach((url) => parts.push({ type: "image_url", image_url: { url } }));
      list.push({ role, content: parts });
    } else {
      list.push({ role, content: safeText });
    }
  };

  for (const stage of swarmStages) {
    if (aborted) break;

    let stageFailed = false;
    let autoNudgeCount = 0;
    let didMutateThisTurn = false;
    let nextToolChoice = "auto";
    const MAX_STEPS = 25;

    for (let step = 0; step < MAX_STEPS; step++) {
      const liveWrap = appendEntryDOM({ role: "assistant", content: "", swarmLabel: stage.label }, true);
      const bodyEl = liveWrap.querySelector(".md-body");
      const thinkingSlot = liveWrap.querySelector(".thinking-slot");
      const toolSlot = liveWrap.querySelector(".tool-slot");
      const dotEl = liveWrap.querySelector(".bullet-dot");
      const cookedEl = liveWrap.querySelector(".cooked-line");

      const startTime = performance.now();
      abortController = new AbortController();
      let fullContent = "";
      let fullReasoning = "";
      let errorText = "";
      let streamMeta = { finishReason: "", sawDone: false, toolCallTruncated: false, nativeToolCalls: [] };

      const compactToolOutput = (rawOut, isRecent) => {
        const str = String(rawOut || "(ok)");
        const limit = isRecent ? 14000 : 520;
        if (str.length <= limit) return str;
        if (isRecent) {
          return str.slice(0, 12000) + `\n... [обрезано ${str.length - 13200} симв.] ...\n` + str.slice(-1200);
        }
        return str.slice(0, 260) + `\n... [архивировано ${str.length - 400} симв. для экономии контекста] ...\n` + str.slice(-140);
      };

      const toolMsgIndices = [];
      const userImgIndices = [];
      const toolImgIndices = [];
      for (let ti = 0; ti < chat.messages.length; ti++) {
        const cm = chat.messages[ti];
        if (cm.role === "tool_feedback") {
          toolMsgIndices.push(ti);
          if (Array.isArray(cm.images) && cm.images.length > 0) toolImgIndices.push(ti);
        } else if (cm.role === "user" && Array.isArray(cm.images) && cm.images.length > 0) {
          userImgIndices.push(ti);
        }
      }
      const recentToolCutoff = toolMsgIndices.length > 6 ? toolMsgIndices[toolMsgIndices.length - 6] : -1;
      const keepUserImgSet = new Set(userImgIndices.slice(-2));
      const keepToolImgSet = new Set(toolImgIndices.slice(-1));

      const apiMessages = [{ role: "system", content: buildSystemPrompt(memText, false, stage.role) }];
      for (let mi = 0; mi < chat.messages.length; mi++) {
        const m = chat.messages[mi];
        const isRecentTool = mi >= recentToolCutoff;
        if (m.role === "user") {
          const imgsForApi = keepUserImgSet.has(mi) ? (m.images || []) : [];
          pushMergedApiMessage(apiMessages, "user", m.content, imgsForApi);
        } else if (m.role === "assistant") {
          if (Array.isArray(m.nativeToolCalls) && m.nativeToolCalls.length > 0 && appState.access_mode !== "chat") {
            apiMessages.push({
              role: "assistant",
              content: m.content || "",
              tool_calls: m.nativeToolCalls
            });
          } else if (!m.error && (m.rawContent || m.content)) {
            const rawTxt = String(m.rawContent || m.content || "");
            const trimmedTxt = (!isRecentTool && rawTxt.length > 4000)
              ? (rawTxt.slice(0, 3200) + "\n... [сокращено для экономии контекста]")
              : rawTxt;
            pushMergedApiMessage(apiMessages, "assistant", trimmedTxt);
          }
        } else if (m.role === "tool_feedback") {
          const prevMsg = apiMessages.length > 0 ? apiMessages[apiMessages.length - 1] : null;
          if (
            Array.isArray(m.toolResults) &&
            m.toolResults.length > 0 &&
            prevMsg &&
            prevMsg.role === "assistant" &&
            Array.isArray(prevMsg.tool_calls) &&
            prevMsg.tool_calls.length > 0 &&
            appState.access_mode !== "chat"
          ) {
            m.toolResults.forEach((tr) => {
              apiMessages.push({
                role: "tool",
                tool_call_id: tr.tool_call_id,
                name: tr.name,
                content: compactToolOutput(tr.output || "(ok)", isRecentTool)
              });
            });
            const toolImgsForApi = keepToolImgSet.has(mi) ? (m.images || []) : [];
            if (toolImgsForApi.length > 0) {
              pushMergedApiMessage(apiMessages, "user", "Скриншот из выполненного инструмента:", toolImgsForApi);
            }
          } else {
            const toolImgsForApi = keepToolImgSet.has(mi) ? (m.images || []) : [];
            pushMergedApiMessage(apiMessages, "user", compactToolOutput(m.content, isRecentTool), toolImgsForApi);
          }
        }
      }

      const msgCharLen = (msg) => {
        if (typeof msg.content === "string") return msg.content.length;
        if (Array.isArray(msg.content)) return msg.content.reduce((a, p) => a + (p.text ? p.text.length : 1200), 0);
        return 200;
      };
      let totalChars = apiMessages.reduce((acc, item) => acc + msgCharLen(item), 0);
      while (totalChars > 115000 && apiMessages.length > 5) {
        const removed = apiMessages.splice(1, 1)[0];
        totalChars -= msgCharLen(removed);
        while (apiMessages.length > 2 && (apiMessages[1].role === "tool" || apiMessages[1].role === "assistant")) {
          const orphan = apiMessages.splice(1, 1)[0];
          totalChars -= msgCharLen(orphan);
        }
      }

      if (stage.directive && step === 0) {
        pushMergedApiMessage(apiMessages, "user", `[Системная директива роя] ${stage.directive}`);
      }

      let streamRenderTimer = null;
      let mascotCodingSet = false;
      const flushStreamDOM = () => {
        if (streamRenderTimer) {
          clearTimeout(streamRenderTimer);
          streamRenderTimer = null;
        }
        if (fullReasoning) {
          const preEl = thinkingSlot.querySelector("pre");
          if (preEl) {
            preEl.textContent = fullReasoning;
          } else {
            thinkingSlot.innerHTML = `<details class="thinking-box" open><summary>${buildThinkingSummaryHTML(true)}</summary><pre>${escapeHtml(fullReasoning)}</pre></details>`;
          }
        }
        if (!errorText && fullContent) {
          const vis = stripIncompleteToolTag(fullContent);
          bodyEl.innerHTML = vis ? formatMarkdown(vis, s) : "";
        }
      };
      const scheduleStreamDOM = () => {
        if (streamRenderTimer) return;
        streamRenderTimer = setTimeout(flushStreamDOM, 50);
      };

      try {
        streamMeta = await streamSingleModel({
          prov,
          model: prov.selected_model,
          apiMessages,
          useTools: appState.access_mode !== "chat",
          toolChoice: appState.access_mode !== "chat" ? nextToolChoice : "auto",
          signal: abortController.signal,
          onReasoning: (c) => {
            fullReasoning += c;
            scheduleStreamDOM();
          },
          onContent: (c) => {
            fullContent += c;
            if (!mascotCodingSet && fullContent.includes("```")) {
              mascotCodingSet = true;
              setMascotState("coding");
            }
            scheduleStreamDOM();
          },
          onError: (err) => {
            errorText = err;
            if (streamRenderTimer) {
              clearTimeout(streamRenderTimer);
              streamRenderTimer = null;
            }
            bodyEl.innerHTML = `<div class="error-banner">${escapeHtml(err)}</div>`;
            setMascotState("error");
          }
        });
      } catch (err) {
        aborted = true;
        errorText = err.name === "AbortError" ? "Прервано" : err.message;
        if (!fullContent) bodyEl.innerHTML = `<div class="error-banner">${escapeHtml(errorText)}</div>`;
      } finally {
        flushStreamDOM();
        dotEl.classList.remove("pulse");
        if (!fullReasoning.trim()) {
          thinkingSlot.innerHTML = "";
        } else {
          thinkingSlot.querySelectorAll(".mini-kasper-dancer").forEach((el) => el.classList.add("paused"));
        }
      }

      const elapsedSec = Math.max(0.2, (performance.now() - startTime) / 1000);
      const approxTokens = Math.max(1, Math.round((fullContent.length + fullReasoning.length) / 3.5));
      const metaLine = `Cooked for ${Math.max(1, Math.round(elapsedSec))}s · ~${approxTokens} tok (${Math.round(approxTokens / elapsedSec)} tok/s) · done ${nowHHMM()}`;
      if (s.enable_tok_stats !== false) {
        cookedEl.innerHTML = `<span class="cooked-star">*</span> <span>${escapeHtml(metaLine)}</span>`;
      }

      const extracted = extractToolCalls(fullContent, fullReasoning);
      const usedNativeCalls = Array.isArray(streamMeta.nativeToolCalls) && streamMeta.nativeToolCalls.length > 0;
      const toolCalls = usedNativeCalls
        ? streamMeta.nativeToolCalls.map((tc, i) => ({
            id: tc.id || `call_${Date.now()}_${i}`,
            tool: tc.tool,
            args: tc.args || {}
          }))
        : extracted.toolCalls.map((tc, i) => ({
            id: `call_${Date.now()}_${i}`,
            tool: tc.tool,
            args: tc.args || {}
          }));

      const visibleClean = stripIncompleteToolTag(extracted.cleanText);
      bodyEl.innerHTML = visibleClean
        ? formatMarkdown(visibleClean, s)
        : (errorText ? `<div class="error-banner">${escapeHtml(errorText)}</div>` : "");
      const liveCopyBtn = liveWrap.querySelector(".msg-copy-btn");
      const finalCopyText = visibleClean || errorText;
      if (liveCopyBtn && finalCopyText) {
        liveCopyBtn.style.display = "";
        liveCopyBtn.addEventListener("click", () => copyMessageText(finalCopyText, liveCopyBtn));
      }

      const assistantRecord = {
        role: "assistant",
        content: visibleClean,
        rawContent: fullContent,
        reasoning: fullReasoning,
        swarmLabel: stage.label || "",
        error: visibleClean ? "" : errorText,
        meta: metaLine
      };

      if (!toolCalls.length || appState.access_mode === "chat" || aborted || errorText) {
        if (visibleClean || fullReasoning || errorText) {
          chat.messages.push(assistantRecord);
          await persistChat(chat);
        }

        const hasUnclosedToolTag = /<tool_call/i.test(fullContent.replace(/<tool_call[^>]*>[\s\S]*?<\/tool_call>/gi, ""));
        const hitLengthLimit = streamMeta.finishReason === "length";
        const droppedMidStream =
          !streamMeta.sawDone &&
          !streamMeta.finishReason &&
          (fullContent.length > 0 || fullReasoning.length > 0);
        const brokenToolCall = streamMeta.toolCallTruncated || hasUnclosedToolTag;
        const emptyAfterThinking = !visibleClean.trim() && fullReasoning.trim().length > 0;
        const tailText = visibleClean.trim().slice(-500);
        const tailThinking = fullReasoning.trim().slice(-500);

        const looksFinished = /(?:готово[!.]|завершено|успешно собран|exe-файл создан|сборка завершена|всё готово|задача выполнена)/i.test(tailText);

        const thinkingPlannedTool =
          appState.access_mode !== "chat" &&
          !looksFinished &&
          visibleClean.length < 500 &&
          !visibleClean.includes("```") &&
          /\b(?:list_dir|read_file|edit_file|write_file|create_project|powershell|search_index|screenshot|fetch_url|read_doc|open_canvas|save_memory|read_skill)\b/i.test(tailThinking);

        const promiseWithoutAction =
          appState.access_mode !== "chat" &&
          !looksFinished &&
          visibleClean.length > 0 &&
          visibleClean.length < 700 &&
          !visibleClean.includes("```") &&
          /(?:(?:^|[.!?\n]\s*)(?:давайте?|сейчас|теперь|далее|сначала|для начала|следующим шагом|приступаю|перехожу|нужно|попробую|начну|начнём|я)\s+(?:я\s+)?(?:провер|прочита|посмотр|изуч|откро|созда|напиш|запиш|перезапиш|выполн|запуст|сдела|обнов|исправ|установ|добав|собер|попроб)|(?:^|[.!?\n]\s*)(?:посмотрим|посмотрю|проверим|проверю|прочитаем|прочитаю|изучим|изучу|откроем|открою|создадим|создам|исправим|исправлю|обновим|обновлю|перезапишем|перезапишу|выполним|выполню|запустим|запущу|соберём|соберу)\b)/i.test(tailText);

        const fakeEditWithoutTool =
          appState.access_mode !== "chat" &&
          !didMutateThisTurn &&
          visibleClean.includes("```") &&
          /(?:я\s+(?:прочитал|исправил|обновил|перезаписал|изменил|создал|убрал|добавил)|вот\s+исправленн|дублирование\s+устранено|изменения\s+(?:внесены|записаны|сохранены)|файл\s+(?:обновлён|исправлен|перезаписан))/i.test(visibleClean);

        const needsToolNudge =
          appState.access_mode !== "chat" &&
          (emptyAfterThinking || thinkingPlannedTool || promiseWithoutAction || fakeEditWithoutTool || brokenToolCall);

        if (
          !toolCalls.length &&
          !aborted &&
          !errorText &&
          autoNudgeCount < 5 &&
          (needsToolNudge || hitLengthLimit || droppedMidStream)
        ) {
          autoNudgeCount += 1;
          nextToolChoice = needsToolNudge ? "required" : "auto";
          let nudgePrompt = "Ты описал намерение словами, но НЕ вызвал инструмент! Прямо сейчас вызови нужный инструмент (list_dir, read_file, edit_file, write_file или powershell) и выполни следующий шаг задачи.";
          if (fakeEditWithoutTool) {
            nudgePrompt = "Ты показал код в чате, но НЕ изменил файл на диске! Прямо сейчас вызови инструмент edit_file или write_file, чтобы реально сохранить изменения.";
          } else if (brokenToolCall) {
            nudgePrompt = "Вызов инструмента оборвался из-за лимита токенов. Используй edit_file вместо перезаписи большого файла целиком или разбей действие на компактные шаги.";
          } else if (hitLengthLimit || droppedMidStream) {
            nudgePrompt = "Предыдущий ответ оборвался на полуслове (лимит вывода или обрыв соединения). Продолжи ровно с того места, где остановился, и доведи задачу до конца.";
          }
          setHint(`↻ Автопродолжение (${autoNudgeCount}/5)...`);
          chat.messages.push({ role: "tool_feedback", content: nudgePrompt });
          continue;
        }

        if (errorText && !visibleClean) stageFailed = true;
        break;
      }

      autoNudgeCount = 0;
      nextToolChoice = "auto";
      if (usedNativeCalls) {
        assistantRecord.nativeToolCalls = toolCalls.map((tc) => ({
          id: tc.id,
          type: "function",
          function: {
            name: tc.tool,
            arguments: JSON.stringify(tc.args || {})
          }
        }));
      }

      setMascotState("pcwork");
      const toolActions = toolCalls.map((tc) => ({
        id: tc.id,
        tool: tc.tool,
        args: tc.args,
        status: ((appState.access_mode === "ask") || Boolean(chat.hasUntrustedWeb)) ? "ask" : "running",
        output: ""
      }));
      assistantRecord.toolActions = toolActions;
      toolSlot.innerHTML = renderToolActionsListHTML(toolActions);

      const feedbackTextParts = [];
      const feedbackToolResults = [];
      const feedbackAllImages = [];
      for (let tIdx = 0; tIdx < toolActions.length; tIdx++) {
        const toolAction = toolActions[tIdx];
        const mustAsk = (appState.access_mode === "ask") || Boolean(chat.hasUntrustedWeb);
        if (mustAsk) {
          toolAction.status = "ask";
          toolSlot.innerHTML = renderToolActionsListHTML(toolActions);
          const allowed = await askUserPermission();
          if (!allowed) {
            toolAction.status = "denied";
            toolAction.output = "Отклонено пользователем.";
            toolSlot.innerHTML = renderToolActionsListHTML(toolActions);
            feedbackTextParts.push(`<tool_result tool="${toolAction.tool}" status="denied">Отклонено пользователем.</tool_result>`);
            feedbackToolResults.push({
              tool_call_id: toolAction.id,
              name: toolAction.tool,
              status: "denied",
              output: "Отклонено пользователем."
            });
            continue;
          }
        }

        toolAction.status = "running";
        toolSlot.innerHTML = renderToolActionsListHTML(toolActions);
        try {
          const execRes = await fetch("/api/exec", {
            method: "POST",
            headers: apiHeaders(),
            body: JSON.stringify({ tool: toolAction.tool, args: toolAction.args })
          });
          const execData = await execRes.json();
          toolAction.status = execData.ok ? "ok" : "err";
          toolAction.output = execData.output || "";
          if (execData.ok && ["edit_file", "write_file", "create_project", "powershell"].includes(toolAction.tool)) {
            didMutateThisTurn = true;
          }
          if (execData.from_web) chat.hasUntrustedWeb = true;
          if (execData.backup_path) toolAction.backup_path = execData.backup_path;
          if (execData.image_data_url) {
            toolAction.screenshot_url = execData.image_data_url;
            feedbackAllImages.push(execData.image_data_url);
          }
          if (execData.canvas_payload && s.enable_canvas !== false) {
            renderInCanvas(
              execData.canvas_payload.code,
              execData.canvas_payload.lang || "html",
              execData.canvas_payload.title || "Live Canvas",
              "",
              s,
              setHint
            );
          } else if (execData.ok && s.enable_canvas !== false) {
            if (toolAction.tool === "write_file" && /\.html?$/i.test(String(toolAction.args.path || ""))) {
              openProjectFileInCanvas(toolAction.args.path, toolAction.args.content || "", s, getProjectsDir());
            } else if (toolAction.tool === "create_project" && toolAction.args && typeof toolAction.args.files === "object") {
              const htmlKey = Object.keys(toolAction.args.files).find((k) => /\.html?$/i.test(k));
              if (htmlKey) {
                const projFolder = String(toolAction.args.name || "").trim().replace(/[\\/]+$/, "");
                const fullRel = projFolder ? `${projFolder}/${htmlKey}` : htmlKey;
                openProjectFileInCanvas(fullRel, toolAction.args.files[htmlKey] || "", s, getProjectsDir());
              }
            }
          }
        } catch (e) {
          toolAction.status = "err";
          toolAction.output = e.message;
        }

        toolSlot.innerHTML = renderToolActionsListHTML(toolActions);
        feedbackTextParts.push(`<tool_result tool="${toolAction.tool}" status="${toolAction.status}">\n${toolAction.output}\n</tool_result>`);
        feedbackToolResults.push({
          tool_call_id: toolAction.id,
          name: toolAction.tool,
          status: toolAction.status,
          output: toolAction.output || "(ok)"
        });
      }

      chat.messages.push(assistantRecord);
      if (feedbackTextParts.length > 0) {
        chat.messages.push({
          role: "tool_feedback",
          content: feedbackTextParts.join("\n\n"),
          toolResults: feedbackToolResults,
          images: feedbackAllImages
        });
      }
      await persistChat(chat);

      if (step === MAX_STEPS - 1) {
        appendEntryDOM({
          role: "assistant",
          content: `⚠ Достигнут лимит шагов агента (${MAX_STEPS}). Напиши «продолжай», если задача ещё не завершена.`,
          meta: "limit"
        });
      }
    }
    if (stageFailed) break;
  }

  setRunningUI(false);
  playDoneChime(false);
}

// ==================== Zoom ====================
const zoomStyleEl = document.createElement("style");
document.head.appendChild(zoomStyleEl);

function applyMascotZoom(scale) {
  const wrap = document.getElementById("mascotWrap");
  if (!wrap) return;
  if (document.body.classList.contains("mini-mode")) {
    wrap.style.width = "44px";
    wrap.style.height = "44px";
    return;
  }
  const mascotPx = Math.round(64 * scale);
  wrap.style.width = mascotPx + "px";
  wrap.style.height = mascotPx + "px";
}

function applyChatZoom(size) {
  chatFontSize = Math.min(26, Math.max(10, Math.round(size * 10) / 10));
  const scale = Number((chatFontSize / 13.5).toFixed(3));
  const codeSize = Math.max(9, Math.round((chatFontSize - 1) * 10) / 10);
  document.documentElement.style.setProperty("--zoom-scale", String(scale));
  zoomStyleEl.textContent = `#terminalScroll, #promptInput { font-size: ${chatFontSize}px !important; } .code-block pre, .md-body code, .tool-cmd { font-size: ${codeSize}px !important; }`;
  applyMascotZoom(scale);
  localStorage.setItem("kasper_font_size", String(chatFontSize));
}

// ==================== Plugins ====================
async function refreshPluginsList() {
  try {
    const res = await fetch("/api/plugins", { headers: { "X-Kasper-Token": SESSION_TOKEN } });
    if (!res.ok) return;
    const data = await res.json();
    installedPlugins = Array.isArray(data.plugins) ? data.plugins : [];
    renderPluginsManager();
    updateTopPills();
  } catch (e) {}
}

function renderPluginsManager() {
  const box = document.getElementById("pluginsManagerList");
  const statusEl = document.getElementById("pluginsStatusText");
  if (!box) return;
  const masterOn = !(appState.settings && appState.settings.enable_plugins === false);
  const activeCnt = installedPlugins.filter((p) => p.enabled).length;
  if (statusEl) {
    statusEl.textContent = installedPlugins.length
      ? `Установлено: ${installedPlugins.length} · Включено: ${masterOn ? activeCnt : 0}`
      : "Пока нет установленных плагинов";
  }
  box.innerHTML = "";
  if (!installedPlugins.length) {
    box.innerHTML = `<div style="padding:12px; border:1px dashed var(--border); border-radius:6px; color:var(--text-muted); font-size:11.5px; text-align:center;">Скачай плагин Claude Code с GitHub (.zip / SKILL.md / .mcp.json) или .py и перетащи его в рамку выше.</div>`;
    return;
  }
  installedPlugins.forEach((pl) => {
    const isOn = masterOn && !!pl.enabled;
    const card = document.createElement("div");
    card.className = "plugin-card" + (isOn ? "" : " disabled");

    const badgeCls = pl.kind === "mcp" ? "mcp" : (pl.kind === "python" ? "python" : "");
    const badgeTxt = pl.badge || "Claude";

    const info = document.createElement("div");
    info.className = "plugin-card-info";
    info.innerHTML = `<div class="plugin-card-title"><span class="plugin-kind-badge ${badgeCls}">${escapeHtml(badgeTxt)}</span><span>${escapeHtml(pl.title)}</span><span class="plugin-card-file">(${escapeHtml(pl.filename)})</span></div><div class="plugin-card-desc">${escapeHtml(pl.description)}</div>`;

    const actions = document.createElement("div");
    actions.className = "plugin-card-actions";

    const sw = document.createElement("label");
    sw.className = "switch";
    sw.title = isOn ? "Выключить плагин" : "Включить плагин";
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.checked = !!pl.enabled;
    chk.disabled = !masterOn;
    chk.addEventListener("change", () => toggleSinglePlugin(pl.id, chk.checked));
    const sl = document.createElement("span");
    sl.className = "slider";
    sw.appendChild(chk);
    sw.appendChild(sl);

    const delBtn = document.createElement("button");
    delBtn.className = "plugin-del-btn";
    delBtn.textContent = "✕";
    delBtn.title = "Удалить плагин";
    delBtn.addEventListener("click", () => deleteInstalledPlugin(pl.id, pl.title));

    actions.appendChild(sw);
    actions.appendChild(delBtn);
    card.appendChild(info);
    card.appendChild(actions);
    box.appendChild(card);
  });
}

async function onMasterPluginsToggle(checked) {
  appState.settings.enable_plugins = !!checked;
  renderPluginsManager();
  updateTopPills();
  await persistState();
}

async function toggleSinglePlugin(pluginId, enabled) {
  const disabled = new Set(Array.isArray(appState.settings.disabled_plugins) ? appState.settings.disabled_plugins : []);
  if (enabled) disabled.delete(pluginId);
  else disabled.add(pluginId);
  appState.settings.disabled_plugins = Array.from(disabled);
  installedPlugins.forEach((p) => {
    if (p.id === pluginId) p.enabled = enabled;
  });
  renderPluginsManager();
  updateTopPills();
  await persistState();
}

async function deleteInstalledPlugin(pluginId, title) {
  if (!confirm(`Удалить плагин «${title}»?`)) return;
  try {
    const res = await fetch("/api/plugins/delete", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ id: pluginId })
    });
    const data = await res.json();
    if (data.ok) {
      appState.settings.disabled_plugins = (appState.settings.disabled_plugins || []).filter((x) => x !== pluginId);
      installedPlugins = data.plugins || [];
      renderPluginsManager();
      updateTopPills();
      setHint(data.message || "Плагин удалён");
    }
  } catch (e) {}
}

async function openPluginsFolder() {
  try {
    await fetch("/api/plugins/open_dir", { method: "POST", headers: apiHeaders(), body: "{}" });
  } catch (e) {}
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("Ошибка чтения файла"));
    reader.readAsDataURL(file);
  });
}

async function handlePluginDropFiles(fileList) {
  const statusEl = document.getElementById("pluginsStatusText");
  for (const file of fileList) {
    if (!/\.(py|zip|md|json)$/i.test(file.name)) {
      if (statusEl) statusEl.textContent = `Пропущен ${file.name} (нужен .zip, .md, .json или .py)`;
      continue;
    }
    if (statusEl) statusEl.textContent = `Установка ${file.name}...`;
    try {
      const b64 = await readFileAsDataUrl(file);
      const res = await fetch("/api/plugins/upload", {
        method: "POST",
        headers: apiHeaders(),
        body: JSON.stringify({ filename: file.name, content_b64: b64 })
      });
      const data = await res.json();
      if (data.ok) {
        if (Array.isArray(data.installed)) {
          const disabled = new Set(appState.settings.disabled_plugins || []);
          data.installed.forEach((id) => disabled.delete(id));
          appState.settings.disabled_plugins = Array.from(disabled);
        }
        appState.settings.enable_plugins = true;
        const masterChk = document.getElementById("cfg_enable_plugins");
        if (masterChk) masterChk.checked = true;
        installedPlugins = data.plugins || [];
        renderPluginsManager();
        updateTopPills();
        if (statusEl) statusEl.textContent = data.message || "Плагин установлен!";
      } else if (statusEl) {
        statusEl.textContent = data.message || "Ошибка установки";
      }
    } catch (e) {
      if (statusEl) statusEl.textContent = "Ошибка: " + e.message;
    }
  }
  const inp = document.getElementById("pluginFileInput");
  if (inp) inp.value = "";
}

// ==================== Hotkeys, Mini Mode, Circle Search, Projects Dir ====================
function codeToHotkeyToken(code) {
  if (!code) return "";
  if (code.startsWith("Key") && code.length === 4) return code.slice(3).toUpperCase();
  if (code.startsWith("Digit") && code.length === 6) return code.slice(5);
  if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) return code;
  const map = {
    Space: "Space", Tab: "Tab", Enter: "Enter",
    Insert: "Insert", Delete: "Delete", Home: "Home", End: "End",
    PageUp: "PageUp", PageDown: "PageDown",
    ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right",
    Backquote: "~", Minus: "-", Equal: "=",
    BracketLeft: "[", BracketRight: "]", Backslash: "\\",
    Semicolon: ";", Quote: "'", Comma: ",", Period: ".", Slash: "/"
  };
  return map[code] || "";
}

function bindHotkeyRecorder(inputEl) {
  if (!inputEl) return;
  inputEl.addEventListener("keydown", (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (["Control", "Shift", "Alt", "Meta"].includes(e.key)) return;
    if (e.key === "Backspace") {
      inputEl.value = "";
      return;
    }
    const mainKey = codeToHotkeyToken(e.code);
    if (!mainKey) return;
    const parts = [];
    if (e.ctrlKey) parts.push("Ctrl");
    if (e.altKey) parts.push("Alt");
    if (e.shiftKey) parts.push("Shift");
    if (e.metaKey) parts.push("Win");
    if (!parts.length && !/^F\d+$/.test(mainKey)) return;
    parts.push(mainKey);
    inputEl.value = parts.join("+");
  });
}

function setMiniModeUI(isMini) {
  document.body.classList.toggle("mini-mode", !!isMini);
  applyMascotZoom(chatFontSize / 13.5);
  setTimeout(fitChatBgVideo, 40);
  const scroll = document.getElementById("terminalScroll");
  if (scroll) scroll.scrollTop = scroll.scrollHeight;
}
window.setMiniModeUI = setMiniModeUI;

async function requestMiniModeToggle(forceState = null) {
  try {
    const payload = forceState === null ? {} : { force: !!forceState };
    const res = await fetch("/api/toggle_mini", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify(payload)
    });
    if (res.ok) {
      const data = await res.json();
      setMiniModeUI(!!data.mini_mode);
    }
  } catch (e) {}
}

async function refreshCircleHotkeyStatus() {
  const stEl = document.getElementById("circleHotkeyStatus");
  const miniStEl = document.getElementById("miniHotkeyStatus");
  const tgStEl = document.getElementById("tgBridgeStatus");
  try {
    // Use ?peek=1 so reading status in Settings NEVER consumes pending Circle/PTT events
    const res = await fetch("/api/circle_pending?peek=1", { headers: { "X-Kasper-Token": SESSION_TOKEN } });
    if (!res.ok) return;
    const data = await res.json();
    if (stEl && data.hotkey_status) {
      stEl.textContent = (data.hotkey_ok ? "✓ " : "⚠ ") + data.hotkey_status;
      stEl.style.color = data.hotkey_ok ? "var(--ok)" : "var(--danger)";
    }
    if (miniStEl && data.mini_hotkey_status) {
      miniStEl.textContent = (data.mini_hotkey_ok ? "✓ " : "⚠ ") + data.mini_hotkey_status;
      miniStEl.style.color = data.mini_hotkey_ok ? "var(--ok)" : "var(--danger)";
    }
    if (tgStEl && data.tg_status) {
      tgStEl.textContent = (data.tg_ok ? "✓ " : "⚠ ") + data.tg_status;
      tgStEl.style.color = data.tg_ok ? "var(--ok)" : "var(--danger)";
    }
  } catch (e) {}
}

async function triggerCircleSearch(customPrompt = "") {
  if (isGenerating) return;
  if (appState.settings && appState.settings.enable_circle_search === false) {
    setHint("Circle to Search отключён в настройках");
    return;
  }
  setHint("Обведи нужную область на экране...");
  try {
    const res = await fetch("/api/circle_search", { method: "POST", headers: apiHeaders() });
    const data = await res.json();
    if (data.ok && data.image) {
      pendingImages.push(data.image);
      renderPendingImages();
      const input = document.getElementById("promptInput");
      if (!input.value.trim()) {
        input.value = customPrompt || "Что выделено на экране? Объясни или помоги с этим.";
      }
      await sendMessage();
    } else {
      setHint(data.error || "Выделение отменено");
    }
  } catch (e) {
    setHint("Ошибка Circle to Search: " + e.message);
  }
}

const pendingPttQueue = [];
const pendingCircleQueue = [];

function startCircleHotkeyPollLoop() {
  const tick = async () => {
    try {
      const res = await fetch("/api/circle_pending", { headers: { "X-Kasper-Token": SESSION_TOKEN } });
      if (res.ok) {
        const data = await res.json();
        if (typeof data.mini_mode === "boolean" && document.body.classList.contains("mini-mode") !== data.mini_mode) {
          setMiniModeUI(data.mini_mode);
        }
        if (data.ptt_prompt && String(data.ptt_prompt).trim()) {
          pendingPttQueue.push(String(data.ptt_prompt).trim());
        }
        if (data.image && !(appState.settings && appState.settings.enable_circle_search === false)) {
          pendingCircleQueue.push(data.image);
        }
        if (!isGenerating) {
          if (pendingCircleQueue.length > 0) {
            const img = pendingCircleQueue.shift();
            pendingImages.push(img);
            renderPendingImages();
            const input = document.getElementById("promptInput");
            if (!input.value.trim()) {
              input.value = "Что выделено на экране? Объясни или помоги с этим.";
            }
            await sendMessage();
          } else if (pendingPttQueue.length > 0) {
            const voicePrompt = pendingPttQueue.shift();
            const input = document.getElementById("promptInput");
            input.value = voicePrompt;
            await sendMessage();
          }
        }
      }
    } catch (e) {}
    setTimeout(tick, 700);
  };
  setTimeout(tick, 700);
}

function startClipboardWatcherLoop() {
  setInterval(async () => {
    if (!appState.settings || !appState.settings.enable_clipboard_watcher || isGenerating) return;
    try {
      const res = await fetch("/api/clipboard", { headers: { "X-Kasper-Token": SESSION_TOKEN } });
      if (!res.ok) return;
      const data = await res.json();
      const txt = (data.text || "").trim();
      if (txt && txt !== lastSeenClipboard) {
        lastSeenClipboard = txt;
        if (txt.length > 25 && /(Traceback|Exception|Error:|Ошибка|Fatal|Failed)/i.test(txt)) {
          setHint("📋 В буфере обнаружена ошибка! Напиши: разбери @clip");
        }
      }
    } catch (e) {}
  }, 4000);
}

async function browseProjectsDir() {
  const inp = document.getElementById("cfg_projects_dir");
  try {
    const res = await fetch("/api/pick_projects_dir", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ initial_dir: inp ? inp.value : getProjectsDir() })
    });
    const data = await res.json();
    if (data.ok && data.path && inp) {
      inp.value = data.path;
    }
  } catch (e) {}
}

async function openProjectsDirInExplorer() {
  const inp = document.getElementById("cfg_projects_dir");
  try {
    await fetch("/api/open_projects_dir", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ path: inp ? inp.value : getProjectsDir() })
    });
  } catch (e) {}
}

function setFieldValue(id, val) {
  const el = document.getElementById(id);
  if (el) el.value = val;
}

// ==================== Global Event Delegation (Zero Inline Handlers, Strict CSP) ====================
function bindGlobalEvents() {
  document.addEventListener("click", (e) => {
    const wrap = document.getElementById("topMenuWrap");
    if (wrap && !wrap.contains(e.target)) toggleTopMenu(false);

    const actionEl = e.target.closest("[data-action]");
    if (!actionEl) return;
    const act = actionEl.getAttribute("data-action");
    const s = appState.settings || {};

    switch (act) {
      case "new-chat": createNewChat(); break;
      case "open-settings": openSettingsModal(actionEl.getAttribute("data-tab") || "brain"); break;
      case "toggle-sidebar": toggleSidebar(); break;
      case "add-custom-model": addCustomModelPrompt(); break;
      case "fetch-models": fetchProviderModels(); break;
      case "toggle-top-menu": toggleTopMenu(null, e); break;
      case "cycle-profile": cycleProfile(); break;
      case "toggle-swarm": toggleSwarmMode(); break;
      case "toggle-battle": toggleBattleMode(); break;
      case "toggle-canvas-menu": toggleCanvasPanel(null, s, setHint); toggleTopMenu(false); break;
      case "menu-settings": toggleTopMenu(false); openSettingsModal(actionEl.getAttribute("data-tab") || "brain"); break;
      case "menu-mini-on": toggleTopMenu(false); requestMiniModeToggle(true); break;
      case "menu-hide-tray": toggleTopMenu(false); hideToTray(); break;
      case "circle-search": triggerCircleSearch(); break;
      case "pick-images": document.getElementById("fileInput")?.click(); break;
      case "run-or-stop": handleRunOrStop(); break;
      case "cycle-access-mode": cycleAccessMode(); break;
      case "canvas-tab": switchCanvasTab(actionEl.getAttribute("data-tab") || "preview"); break;
      case "canvas-run": applyCanvasEditor(s, setHint); break;
      case "canvas-viewport": toggleCanvasViewport(); break;
      case "canvas-save": saveCanvasToProject(setHint); break;
      case "canvas-clear": clearCanvas(); break;
      case "canvas-close": toggleCanvasPanel(false, s, setHint); break;
      case "close-settings": closeSettingsModal(); break;
      case "settings-tab": switchSettingsTab(actionEl.getAttribute("data-tab") || "brain", actionEl); break;
      case "reset-jarvis-hotkey": setFieldValue("cfg_jarvis_ptt_hotkey", "Ctrl+Space"); break;
      case "clear-jarvis-hotkey": setFieldValue("cfg_jarvis_ptt_hotkey", ""); break;
      case "toggle-unique-themes": toggleUniqueThemesPanel(); break;
      case "open-themes-dir": openThemesFolder(); break;
      case "browse-projects-dir": browseProjectsDir(); break;
      case "open-projects-dir": openProjectsDirInExplorer(); break;
      case "reset-projects-dir": setFieldValue("cfg_projects_dir", WORK_DIR); break;
      case "reset-circle-hotkey": setFieldValue("cfg_circle_hotkey", "Ctrl+Shift+Space"); break;
      case "clear-circle-hotkey": setFieldValue("cfg_circle_hotkey", ""); break;
      case "reset-mini-hotkey": setFieldValue("cfg_mini_hotkey", "Ctrl+Shift+M"); break;
      case "clear-mini-hotkey": setFieldValue("cfg_mini_hotkey", ""); break;
      case "pick-plugins": document.getElementById("pluginFileInput")?.click(); break;
      case "open-plugins-dir": openPluginsFolder(); break;
      case "refresh-plugins": refreshPluginsList(); break;
      case "delete-provider": deleteEditingProvider(); break;
      case "save-provider": saveProviderModal(); break;
      case "test-sound": playDoneChime(true); break;
      case "save-settings": saveSettingsModal(); break;
      case "close-lightbox": document.getElementById("lightbox")?.classList.remove("open"); break;
      case "open-ext-link": openExternalLink(actionEl); break;
      case "run-code-block": runCodeBlock(actionEl); break;
      case "open-block-canvas": openBlockInCanvas(actionEl, s, setHint); break;
      case "copy-code": copyCode(actionEl); break;
      case "rollback-backup": rollbackBackup(actionEl); break;
      case "perm-allow": resolvePermission(true); break;
      case "perm-deny": resolvePermission(false); break;
      case "open-lightbox": openLightbox(actionEl.getAttribute("src") || ""); break;
      case "pick-battle-winner":
        selectBattleWinner(Number(actionEl.getAttribute("data-msg-index")), Number(actionEl.getAttribute("data-fighter-index")));
        break;
      case "poke-mascot": pokeMascot(); break;
      case "mini-expand": requestMiniModeToggle(false); break;
      default: break;
    }
  });

  document.addEventListener("change", (e) => {
    const el = e.target.closest("[data-change]");
    if (!el) return;
    const ch = el.getAttribute("data-change");
    switch (ch) {
      case "provider": onProviderChange(); break;
      case "model": onModelChange(); break;
      case "reasoning-slider": onReasoningSliderChange(el.value); break;
      case "upload-images": handleFiles(el.files); break;
      case "theme-preview": applyTheme(el.value); break;
      case "font-family-preview": applyFontFamily(el.value); break;
      case "master-plugins-toggle": onMasterPluginsToggle(el.checked); break;
      case "upload-plugins": handlePluginDropFiles(el.files); break;
      default: break;
    }
  });

  document.addEventListener("input", (e) => {
    const el = e.target.closest("[data-input]");
    if (!el) return;
    const inp = el.getAttribute("data-input");
    switch (inp) {
      case "chat-search": renderChatList(); break;
      case "reasoning-slider": onReasoningSliderInput(el.value); break;
      case "video-dim": onVideoDimInput(el.value); break;
      case "video-scale": onVideoScaleInput(el.value); break;
      case "font-weight": applyFontWeight(el.value); break;
      default: break;
    }
  });

  // Rich tooltips in settings modal
  const richTooltip = document.getElementById("richTooltip");
  if (richTooltip) {
    document.querySelectorAll(".toggle-row[data-tip-title]").forEach((row) => {
      row.addEventListener("mouseenter", () => {
        document.getElementById("richTooltipTitle").textContent = row.getAttribute("data-tip-title");
        document.getElementById("richTooltipBody").textContent = row.getAttribute("data-tip-body");
        richTooltip.classList.add("visible");
      });
      row.addEventListener("mousemove", (e) => {
        const pad = 14;
        let left = e.clientX + pad;
        let top = e.clientY + pad;
        const rect = richTooltip.getBoundingClientRect();
        if (left + rect.width > window.innerWidth - 10) left = e.clientX - rect.width - pad;
        if (top + rect.height > window.innerHeight - 10) top = e.clientY - rect.height - pad;
        richTooltip.style.left = Math.max(8, left) + "px";
        richTooltip.style.top = Math.max(8, top) + "px";
      });
      row.addEventListener("mouseleave", () => richTooltip.classList.remove("visible"));
    });
  }

  // Prompt input events
  const promptInput = document.getElementById("promptInput");
  if (promptInput) {
    promptInput.addEventListener("input", function () {
      resetIdleTimer();
      this.style.height = "23px";
      this.style.height = Math.min(this.scrollHeight, 190) + "px";
      renderSlashPopup();
    });

    promptInput.addEventListener("keydown", function (e) {
      resetIdleTimer();
      const slashList = getFilteredSlash(this.value);
      if (slashList.length > 0) {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          slashSelectedIndex = (slashSelectedIndex + 1) % slashList.length;
          renderSlashPopup();
          return;
        }
        if (e.key === "ArrowUp") {
          e.preventDefault();
          slashSelectedIndex = (slashSelectedIndex - 1 + slashList.length) % slashList.length;
          renderSlashPopup();
          return;
        }
        if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
          e.preventDefault();
          applySlashChoice(slashList[slashSelectedIndex].cmd);
          return;
        }
      }
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (!isGenerating) sendMessage();
      } else if (e.key === "Tab" && e.shiftKey) {
        e.preventDefault();
        cycleAccessMode();
      }
    });

    promptInput.addEventListener("paste", async function (e) {
      const items = (e.clipboardData || e.originalEvent.clipboardData).items;
      const imgs = [];
      for (const it of items) {
        if (it.type.startsWith("image/")) imgs.push(it.getAsFile());
      }
      if (imgs.length) {
        e.preventDefault();
        await handleFiles(imgs);
      }
    });
  }

  // Plugin dropzone
  const pluginDropZone = document.getElementById("pluginDropZone");
  if (pluginDropZone) {
    ["dragenter", "dragover"].forEach((evName) => {
      pluginDropZone.addEventListener(evName, (e) => {
        e.preventDefault();
        e.stopPropagation();
        pluginDropZone.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((evName) => {
      pluginDropZone.addEventListener(evName, (e) => {
        e.preventDefault();
        e.stopPropagation();
        pluginDropZone.classList.remove("dragover");
      });
    });
    pluginDropZone.addEventListener("drop", (e) => {
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        handlePluginDropFiles(e.dataTransfer.files);
      }
    });
  }

  // Hotkey recorders
  bindHotkeyRecorder(document.getElementById("cfg_circle_hotkey"));
  bindHotkeyRecorder(document.getElementById("cfg_mini_hotkey"));

  const jarvisPttInput = document.getElementById("cfg_jarvis_ptt_hotkey");
  if (jarvisPttInput) {
    jarvisPttInput.addEventListener("keydown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (["Control", "Shift", "Alt", "Meta"].includes(e.key)) return;
      if (e.key === "Backspace") {
        jarvisPttInput.value = "";
        return;
      }
      const specialSingle = { CapsLock: "CapsLock", Insert: "Insert", Delete: "Delete", Home: "Home", End: "End", PageUp: "PageUp", PageDown: "PageDown" };
      const mainKey = specialSingle[e.code] || codeToHotkeyToken(e.code);
      if (!mainKey) return;
      const parts = [];
      if (e.ctrlKey) parts.push("Ctrl");
      if (e.altKey) parts.push("Alt");
      if (e.shiftKey) parts.push("Shift");
      if (e.metaKey) parts.push("Win");
      parts.push(mainKey);
      jarvisPttInput.value = parts.join("+");
    });
    jarvisPttInput.addEventListener("mousedown", (e) => {
      if (e.button === 3 || e.button === 4) {
        e.preventDefault();
        e.stopPropagation();
        const parts = [];
        if (e.ctrlKey) parts.push("Ctrl");
        if (e.altKey) parts.push("Alt");
        if (e.shiftKey) parts.push("Shift");
        parts.push(e.button === 3 ? "Mouse4" : "Mouse5");
        jarvisPttInput.value = parts.join("+");
      }
    });
  }

  // Zoom wheel & global keyboard shortcuts
  document.addEventListener("wheel", (e) => {
    if (e.ctrlKey) {
      e.preventDefault();
      applyChatZoom(chatFontSize + (e.deltaY < 0 ? 1 : -1));
    }
  }, { passive: false });

  document.addEventListener("keydown", (e) => {
    resetIdleTimer();

    if (e.key === "Escape") {
      if (
        document.activeElement &&
        ["cfg_circle_hotkey", "cfg_jarvis_ptt_hotkey", "cfg_mini_hotkey"].includes(document.activeElement.id)
      ) {
        return;
      }
      toggleTopMenu(false);
      const lb = document.getElementById("lightbox");
      if (lb && lb.classList.contains("open")) { lb.classList.remove("open"); return; }
      const setMod = document.getElementById("settingsModal");
      if (setMod && setMod.classList.contains("open")) { closeSettingsModal(); return; }
    }

    if (pendingPermissionResolver) {
      const activeTag = document.activeElement ? document.activeElement.tagName : "";
      const isTyping = ["INPUT", "TEXTAREA", "SELECT"].includes(activeTag);
      if (e.key === "Enter" && !isTyping) {
        e.preventDefault();
        resolvePermission(true);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        resolvePermission(false);
        return;
      }
    }

    if (!e.ctrlKey) return;
    const k = e.key.toLowerCase();
    if (k === "b") {
      e.preventDefault();
      toggleSidebar();
    } else if (e.key === "=" || e.key === "+") {
      e.preventDefault();
      applyChatZoom(chatFontSize + 1);
    } else if (e.key === "-") {
      e.preventDefault();
      applyChatZoom(chatFontSize - 1);
    } else if (e.key === "0") {
      e.preventDefault();
      applyChatZoom(13.5);
    }
  });
}

async function init() {
  initCanvasSubsystem();
  initThemeWatchers();
  bindGlobalEvents();
  applyChatZoom(chatFontSize);

  try {
    const res = await fetch("/api/state", { headers: { "X-Kasper-Token": SESSION_TOKEN } });
    if (res.ok) {
      const loaded = await res.json();
      if (loaded && typeof loaded === "object") {
        appState = loaded;
      }
    }
  } catch (e) {
    setHint("Локальный режим без загрузки профиля");
  }

  if (!appState.access_mode) appState.access_mode = "ask";
  if (!appState.settings) appState.settings = {};
  if (!Array.isArray(appState.providers)) appState.providers = [];
  if (!Array.isArray(appState.chats)) appState.chats = [];

  applyTheme(appState.settings.theme || "amber");
  applyFontFamily(appState.settings.font_family);
  applyFontWeight(appState.settings.font_weight || 400);
  applyUniqueTheme(
    appState.settings.unique_theme || "",
    appState.settings.video_dim ?? 0.55,
    appState.settings.video_scale ?? 1.0
  );
  await refreshPluginsList();
  updateModeLabel();
  updateTopPills();
  renderSelectors();
  renderMacroBar();

  if (appState.chats.length > 0) {
    currentChatId = appState.chats[0].id;
  } else {
    createNewChat(false);
  }

  renderChatList();
  renderTerminal();
  applyChatZoom(chatFontSize);
  resetIdleTimer();
  startClipboardWatcherLoop();
  startCircleHotkeyPollLoop();
}

init();
