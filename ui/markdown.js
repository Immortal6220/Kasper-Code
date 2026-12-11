import { escapeHtml } from "./constants.js";

function renderInlineFormatted(escapedText, inlineCodes) {
  const links = [];
  let out = escapedText.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)"'<>]+)\)/g, (_, label, href) => {
    const idx = links.length;
    links.push(`<a class="ext-link" data-action="open-ext-link" data-href="${href}">${label}</a>`);
    return `@@EXTLINK_${idx}@@`;
  });
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/~~([^~]+)~~/g, "<del>$1</del>");
  out = out.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
  out = out.replace(/@@EXTLINK_(\d+)@@/g, (_, idx) => links[Number(idx)] || "");
  out = out.replace(/@@INLINECODE_(\d+)@@/g, (_, idx) => `<code>${inlineCodes[Number(idx)] || ""}</code>`);
  return out;
}

export function formatMarkdown(text, settings = {}) {
  const canRunPy = settings.enable_code_runner !== false;
  const canCanvas = settings.enable_canvas !== false;
  const codeBlocks = [];
  const inlineCodes = [];
  const htmlTables = [];
  const htmlLists = [];
  const htmlBlocks = [];

  let cleaned = String(text || "").replace(/\r\n/g, "\n");

  cleaned = cleaned.replace(/```([a-zA-Z0-9_+-]*)[ \t]*\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push({ lang: (lang || "text").trim(), code });
    return `@@CODEBLOCK_${idx}@@`;
  });

  cleaned = cleaned.replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = inlineCodes.length;
    inlineCodes.push(escapeHtml(code));
    return `@@INLINECODE_${idx}@@`;
  });

  cleaned = cleaned.replace(/(?:^|\n)(\|.+\|\n\|[-:| ]+\|\n(?:\|.+\|\n?)+)/g, (match, tbl) => {
    const rows = tbl.trim().split("\n").filter(Boolean);
    if (rows.length < 2) return match;
    const parseRow = (r) => r.split("|").slice(1, -1).map((c) => c.trim());
    const fmtCell = (c) => renderInlineFormatted(escapeHtml(c), inlineCodes);
    const headers = parseRow(rows[0]).map((h) => `<th>${fmtCell(h)}</th>`).join("");
    const bodyRows = rows
      .slice(2)
      .map((r) => `<tr>${parseRow(r).map((c) => `<td>${fmtCell(c)}</td>`).join("")}</tr>`)
      .join("");
    const idx = htmlTables.length;
    htmlTables.push(`<table><thead><tr>${headers}</tr></thead><tbody>${bodyRows}</tbody></table>`);
    return `\n@@HTMLTABLE_${idx}@@\n`;
  });

  cleaned = escapeHtml(cleaned);

  cleaned = cleaned.replace(/^(#{1,4})\s+(.+)$/gm, (_, hashes, title) => {
    const lvl = hashes.length;
    const idx = htmlBlocks.length;
    htmlBlocks.push(`<h${lvl}>${renderInlineFormatted(title, inlineCodes)}</h${lvl}>`);
    return `@@HTMLBLOCK_${idx}@@`;
  });

  cleaned = cleaned.replace(/^---$/gm, () => {
    const idx = htmlBlocks.length;
    htmlBlocks.push("<hr>");
    return `@@HTMLBLOCK_${idx}@@`;
  });

  cleaned = cleaned.replace(/(?:^&gt;\s?.+(?:\n&gt;\s?.+)*)/gm, (block) => {
    const inner = block
      .split("\n")
      .map((l) => renderInlineFormatted(l.replace(/^&gt;\s?/, ""), inlineCodes))
      .join("<br>");
    const idx = htmlBlocks.length;
    htmlBlocks.push(`<blockquote>${inner}</blockquote>`);
    return `@@HTMLBLOCK_${idx}@@`;
  });

  cleaned = renderInlineFormatted(cleaned, inlineCodes);

  cleaned = cleaned.replace(/(?:^\s*[-*]\s+.+(?:\n\s*[-*]\s+.+)*)/gm, (block) => {
    const items = block.split("\n").map((line) => `<li>${line.replace(/^\s*[-*]\s+/, "")}</li>`).join("");
    const idx = htmlLists.length;
    htmlLists.push(`<ul>${items}</ul>`);
    return `@@HTMLLIST_${idx}@@`;
  });

  cleaned = cleaned.replace(/(?:^\s*\d+\.\s+.+(?:\n\s*\d+\.\s+.+)*)/gm, (block) => {
    const items = block.split("\n").map((line) => `<li>${line.replace(/^\s*\d+\.\s+/, "")}</li>`).join("");
    const idx = htmlLists.length;
    htmlLists.push(`<ol>${items}</ol>`);
    return `@@HTMLLIST_${idx}@@`;
  });

  cleaned = cleaned.replace(/\n{2,}/g, "</p><p>");
  cleaned = `<p>${cleaned.replace(/\n/g, "<br>")}</p>`;
  cleaned = cleaned.replace(/<p>\s*(@@(?:HTMLTABLE|HTMLLIST|HTMLBLOCK|CODEBLOCK)_\d+@@)\s*<\/p>/g, "$1");

  cleaned = cleaned.replace(/@@HTMLBLOCK_(\d+)@@/g, (_, idx) => htmlBlocks[Number(idx)] || "");
  cleaned = cleaned.replace(/@@HTMLLIST_(\d+)@@/g, (_, idx) => htmlLists[Number(idx)] || "");
  cleaned = cleaned.replace(/@@HTMLTABLE_(\d+)@@/g, (_, idx) => htmlTables[Number(idx)] || "");
  cleaned = cleaned.replace(/@@CODEBLOCK_(\d+)@@/g, (_, idx) => {
    const b = codeBlocks[Number(idx)];
    const safeLang = escapeHtml(b.lang);
    const isPy = /^(py|python|python3)$/i.test(b.lang);
    const isHtmlOrJs = /^(html|htm|js|javascript|svg)$/i.test(b.lang);
    const runBtn = (canRunPy && isPy) ? `<button class="run-code-btn" data-action="run-code-block">▶ Запустить</button>` : "";
    const canvasBtn = (canCanvas && isHtmlOrJs) ? `<button class="canvas-code-btn" data-action="open-block-canvas" data-lang="${safeLang}">🖼 В Canvas</button>` : "";
    return `<div class="code-block"><div class="code-head"><span>${safeLang}</span><div class="code-head-btns">${canvasBtn}${runBtn}<button class="copy-btn" data-action="copy-code">copy</button></div></div><pre><code>${escapeHtml(b.code)}</code></pre></div>`;
  });

  return cleaned;
}

const KNOWN_TOOL_NAMES = new Set([
  "create_project", "powershell", "read_file", "edit_file", "write_file",
  "list_dir", "open_canvas", "screenshot", "gui_input", "fetch_url",
  "read_doc", "search_index", "save_memory", "read_skill"
]);

function isKnownToolName(name) {
  return KNOWN_TOOL_NAMES.has(name) || /^(?:plugin_|mcp__)[A-Za-z0-9_]+$/.test(name);
}

export function normalizeParsedToolObj(parsed, strict = false) {
  if (!parsed || typeof parsed !== "object") return null;
  const hasExplicitTool =
    typeof parsed.tool === "string" ||
    Boolean(parsed.function && typeof parsed.function.name === "string") ||
    (typeof parsed.name === "string" && ("args" in parsed || "arguments" in parsed));
  if (strict && !hasExplicitTool) return null;

  const toolName = parsed.tool || parsed.name || (parsed.function && parsed.function.name);
  if (!toolName || typeof toolName !== "string") return null;
  const cleanName = toolName.trim();
  if (strict && !isKnownToolName(cleanName)) return null;

  let rawArgs = parsed.args ?? parsed.arguments ?? (parsed.function && parsed.function.arguments) ?? {};
  if (typeof rawArgs === "string") {
    try {
      rawArgs = JSON.parse(rawArgs);
    } catch (e) {
      rawArgs = {};
    }
  }
  return { tool: cleanName, args: (rawArgs && typeof rawArgs === "object") ? rawArgs : {} };
}

export function parseSingleToolJson(rawBlock, strict = false) {
  const jsonStr = rawBlock.trim().replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/i, "").trim();
  try {
    const res = normalizeParsedToolObj(JSON.parse(jsonStr), strict);
    if (res) return res;
  } catch (e) {
    try {
      const sanitized = jsonStr.replace(/"((?:[^"\\]|\\.)*)"/g, (m) =>
        m.replace(/\r/g, "\\r").replace(/\n/g, "\\n").replace(/\t/g, "\\t")
      );
      const res2 = normalizeParsedToolObj(JSON.parse(sanitized), strict);
      if (res2) return res2;
    } catch (e2) {}
  }
  return null;
}

export function extractToolCalls(rawText, fallbackReasoning = "") {
  const regex = /<tool_call[^>]*>\s*([\s\S]*?)\s*<\/tool_call>/gi;
  const toolCalls = [];
  let match;
  while ((match = regex.exec(rawText)) !== null) {
    const parsed = parseSingleToolJson(match[1]);
    if (parsed) toolCalls.push(parsed);
  }
  let cleanText = rawText.replace(/<tool_call[^>]*>[\s\S]*?<\/tool_call>/gi, "").trim();

  if (!toolCalls.length && fallbackReasoning) {
    const rRegex = /<tool_call[^>]*>\s*([\s\S]*?)\s*<\/tool_call>/gi;
    let rMatch;
    while ((rMatch = rRegex.exec(fallbackReasoning)) !== null) {
      const parsed = parseSingleToolJson(rMatch[1]);
      if (parsed) toolCalls.push(parsed);
    }
  }

  if (!toolCalls.length && cleanText) {
    const fenceRegex = /```(?:json)?\s*\n(\{[\s\S]*?\})\s*```/gi;
    let fMatch;
    const matchedBlocks = [];
    while ((fMatch = fenceRegex.exec(cleanText)) !== null) {
      const parsed = parseSingleToolJson(fMatch[1], true);
      if (parsed && parsed.tool) {
        toolCalls.push(parsed);
        matchedBlocks.push(fMatch[0]);
      }
    }
    if (matchedBlocks.length) {
      matchedBlocks.forEach((blk) => { cleanText = cleanText.replace(blk, ""); });
      cleanText = cleanText.trim();
    }
  }

  if (!toolCalls.length) {
    return { cleanText: rawText, toolCalls: [] };
  }
  return { cleanText, toolCalls };
}

export function stripIncompleteToolTag(text) {
  const withoutFull = text.replace(/<tool_call[^>]*>[\s\S]*?<\/tool_call>/gi, "");
  const m = withoutFull.match(/<tool_call\b/i);
  return m ? withoutFull.slice(0, m.index).trim() : withoutFull.trim();
}
