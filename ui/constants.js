const __BOOT = window.__KASPER_BOOT__ || {};

export const MASCOT_SRC = __BOOT.MASCOT_SRC || "";
export const WORK_DIR = __BOOT.WORK_DIR || "";
export const SESSION_TOKEN = __BOOT.SESSION_TOKEN || "";
export const PREVIEW_ORIGIN = __BOOT.PREVIEW_ORIGIN || "";

export const ALL_THEMES = [
  "amber", "matrix", "dracula", "oled", "cyberpunk", "nord",
  "monokai", "tokyo", "gruvbox", "solarized", "synthwave",
  "catppuccin", "crimson", "arctic", "royal", "forest",
  "ocean", "crt", "paper"
];

export const UNIQUE_THEMES = [
  { id: "", title: "Стандартная", sub: "Без видео-фона · классика", palette: "" },
  { id: "halloween", title: "🎃 Хэллоуин", sub: "Кладбище и ведьмак Каспер", palette: "dracula" },
  { id: "forest", title: "🏕 Ночной лес", sub: "Светлячки и кружка у костра", palette: "forest" },
  { id: "winter", title: "❄️ Новый год", sub: "Снегопад и новогодний колпак", palette: "arctic" }
];

export const SETTINGS_BOOL_KEYS = [
  "enable_swarm", "enable_canvas", "enable_battle", "battle_judge",
  "enable_reasoning_level", "enable_profile_switch", "enable_memory",
  "enable_code_runner", "enable_doc_reader", "enable_clipboard_tag",
  "ru_thinking", "enable_smart_index", "enable_plugins",
  "enable_jarvis_ptt", "jarvis_tts", "enable_screenshot", "enable_circle_search",
  "enable_mini_mode", "enable_gui_control", "enable_backups",
  "enable_clipboard_watcher", "enable_web", "enable_telegram",
  "enable_smart_bypass", "minimize_to_tray",
  "enable_emotions", "enable_tok_stats", "enable_slash", "enable_macros", "enable_sound"
];

export const ACCESS_MODES = [
  { id: "ask", cls: "ask", label: "▸▸ со спросом (shift+tab — переключить доступ к ПК)" },
  { id: "full", cls: "full", label: "▸▸ полный доступ (shift+tab — автовыполнение команд на ПК)" },
  { id: "chat", cls: "chat", label: "▸▸ только чат (shift+tab — без управления ПК)" }
];

export const REASONING_STEPS = [
  { id: "off", label: "Выкл" },
  { id: "low", label: "Мин" },
  { id: "medium", label: "Сред" },
  { id: "high", label: "Макс" }
];

export const SLASH_COMMANDS = [
  { cmd: "/screen", desc: "Сделать скриншот экрана и отправить на разбор", key: "enable_screenshot" },
  { cmd: "/circle", desc: "Обвести область на экране (Circle to Search)", key: "enable_circle_search" },
  { cmd: "/sys", desc: "Проверить нагрузку CPU, GPU, ОЗУ и топ процессов", key: null },
  { cmd: "/index", desc: "Найти в локальном индексе: /index запрос", key: "enable_smart_index" },
  { cmd: "/memory", desc: "Показать сохранённую долгую память (MEMORY.md)", key: "enable_memory" },
  { cmd: "/export", desc: "Сохранить текущий диалог в .md файл", key: null },
  { cmd: "/clear", desc: "Очистить сообщения текущего чата", key: null },
  { cmd: "/settings", desc: "Открыть настройки функций, тем и шрифтов", key: null }
];

export const FONT_WEIGHT_LABELS = {
  300: "Тонкий (300)",
  400: "Обычный (400)",
  500: "Средний (500)",
  600: "Полужирный (600)",
  700: "Жирный (700)"
};

export function apiHeaders(extra = {}) {
  return {
    "Content-Type": "application/json",
    "X-Kasper-Token": SESSION_TOKEN,
    ...extra
  };
}

export function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function nowHHMM() {
  const d = new Date();
  return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
}
