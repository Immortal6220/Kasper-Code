import {
  ALL_THEMES,
  FONT_WEIGHT_LABELS,
  MASCOT_SRC,
  UNIQUE_THEMES,
  apiHeaders,
  escapeHtml
} from "./constants.js";

let activeMascotSrc = MASCOT_SRC;
const _cleanMascotCache = {};
let draftUniqueTheme = "";
let currentVideoScale = 1.0;

export function getActiveMascotSrc() {
  return activeMascotSrc;
}

export function getDraftUniqueTheme() {
  return draftUniqueTheme;
}

export function setDraftUniqueTheme(val) {
  draftUniqueTheme = String(val || "");
}

export function applyTheme(themeName) {
  ALL_THEMES.forEach((t) => document.body.classList.remove("theme-" + t));
  if (themeName && themeName !== "amber") {
    document.body.classList.add("theme-" + themeName);
  }
}

export function applyFontFamily(fontVal) {
  const chosen = fontVal || "'Cascadia Code', 'JetBrains Mono', monospace";
  document.documentElement.style.setProperty("--font-mono", chosen);
  document.body.style.fontFamily = chosen;
}

export function applyFontWeight(weightVal) {
  const w = Math.min(700, Math.max(300, Number(weightVal) || 400));
  const boldW = Math.min(900, w + 200);
  document.documentElement.style.setProperty("--font-weight", String(w));
  document.documentElement.style.setProperty("--font-weight-bold", String(boldW));
  document.body.style.fontWeight = String(w);
  const slider = document.getElementById("cfg_font_weight");
  const lbl = document.getElementById("cfg_font_weight_val");
  if (slider) slider.value = String(w);
  if (lbl) lbl.textContent = FONT_WEIGHT_LABELS[w] || String(w);
}

export function loadTransparentMascot(url) {
  if (!url) return Promise.resolve(MASCOT_SRC);
  if (_cleanMascotCache[url]) return Promise.resolve(_cleanMascotCache[url]);
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      try {
        const w = img.naturalWidth || img.width;
        const h = img.naturalHeight || img.height;
        const c = document.createElement("canvas");
        c.width = w;
        c.height = h;
        const ctx = c.getContext("2d");
        ctx.drawImage(img, 0, 0);
        const im = ctx.getImageData(0, 0, w, h);
        const d = im.data;
        const visited = new Uint8Array(w * h);
        const stack = [];
        const isBlackBg = (idx) => {
          const p = idx * 4;
          return d[p] < 28 && d[p + 1] < 28 && d[p + 2] < 28;
        };
        const push = (x, y) => {
          if (x < 0 || y < 0 || x >= w || y >= h) return;
          const idx = y * w + x;
          if (!visited[idx] && isBlackBg(idx)) {
            visited[idx] = 1;
            stack.push(idx);
          }
        };
        for (let x = 0; x < w; x++) { push(x, 0); push(x, h - 1); }
        for (let y = 0; y < h; y++) { push(0, y); push(w - 1, y); }
        while (stack.length) {
          const idx = stack.pop();
          d[idx * 4 + 3] = 0;
          const x = idx % w;
          const y = (idx - x) / w;
          push(x + 1, y);
          push(x - 1, y);
          push(x, y + 1);
          push(x, y - 1);
        }
        ctx.putImageData(im, 0, 0);
        const dataUrl = c.toDataURL("image/png");
        _cleanMascotCache[url] = dataUrl;
        resolve(dataUrl);
      } catch (e) {
        resolve(url);
      }
    };
    img.onerror = () => resolve(MASCOT_SRC);
    img.src = url;
  });
}

export function updateMascotImages(src) {
  activeMascotSrc = src || MASCOT_SRC;
  const mainImg = document.getElementById("bannerMascot");
  if (mainImg) mainImg.src = activeMascotSrc;
  document.querySelectorAll(".mini-kasper-dancer").forEach((el) => {
    el.src = activeMascotSrc;
  });
}

export function fitChatBgVideo() {
  const layer = document.getElementById("chatBgLayer");
  const vid = document.getElementById("chatBgVideo");
  if (!layer || !vid || !document.body.classList.contains("has-video-theme")) return;

  const cw = layer.clientWidth;
  const ch = layer.clientHeight;
  const vw = vid.videoWidth;
  const vh = vid.videoHeight;
  if (!cw || !ch || !vw || !vh) return;

  const coverScale = Math.max(cw / vw, ch / vh);
  const containScale = Math.min(cw / vw, ch / vh);
  const mismatch = coverScale / containScale;

  const maxCropRatio = 1.35;
  const baseScale = mismatch > maxCropRatio ? containScale * maxCropRatio : coverScale;
  const finalScale = baseScale * currentVideoScale;

  const finalW = Math.round(vw * finalScale);
  const finalH = Math.round(vh * finalScale);
  vid.style.width = finalW + "px";
  vid.style.height = finalH + "px";
  vid.classList.toggle("feathered", finalW < cw - 2 || finalH < ch - 2);
}

export function onVideoScaleInput(pctVal) {
  const pct = Math.min(150, Math.max(60, Number(pctVal) || 100));
  currentVideoScale = pct / 100;
  const lbl = document.getElementById("cfg_video_scale_val");
  if (lbl) lbl.textContent = pct === 100 ? "100% (Авто)" : pct + "%";
  fitChatBgVideo();
}

export function onVideoDimInput(pctVal) {
  const pct = Math.min(95, Math.max(0, Number(pctVal) || 0));
  const lbl = document.getElementById("cfg_video_dim_val");
  if (lbl) lbl.textContent = pct + "%";
  const dimmer = document.getElementById("chatBgDimmer");
  if (dimmer) dimmer.style.background = `rgba(10, 10, 14, ${(pct / 100).toFixed(2)})`;
}

export async function applyUniqueTheme(themeId, dimVal = 0.55, scaleVal = null) {
  const vid = document.getElementById("chatBgVideo");
  const dimmer = document.getElementById("chatBgDimmer");
  const safeDim = Math.min(0.95, Math.max(0, Number(dimVal ?? 0.55)));
  if (scaleVal !== null && scaleVal !== undefined) {
    currentVideoScale = Math.min(1.5, Math.max(0.6, Number(scaleVal) || 1.0));
  }
  if (dimmer) {
    dimmer.style.background = `rgba(10, 10, 14, ${safeDim.toFixed(2)})`;
  }
  if (!themeId) {
    document.body.classList.remove("has-video-theme");
    if (vid) {
      vid.pause();
      vid.removeAttribute("data-theme");
      vid.removeAttribute("src");
      vid.load();
    }
    updateMascotImages(MASCOT_SRC);
    return;
  }
  document.body.classList.add("has-video-theme");
  const targetVideo = `/theme_media/${themeId}.mp4`;
  if (vid && vid.getAttribute("data-theme") !== themeId) {
    vid.setAttribute("data-theme", themeId);
    vid.src = targetVideo;
    vid.play().catch(() => {});
  } else if (vid && vid.paused && !document.hidden) {
    vid.play().catch(() => {});
  }
  fitChatBgVideo();
  const cleanSprite = await loadTransparentMascot(`/theme_media/${themeId}.jpg`);
  updateMascotImages(cleanSprite);
}

function syncUniqueThemeCardSelection(grid) {
  grid.querySelectorAll(".utheme-card").forEach((card) => {
    const cid = card.getAttribute("data-theme-id") || "";
    const isSel = draftUniqueTheme === cid;
    card.classList.toggle("active", isSel);
    const badge = card.querySelector(".utheme-active-dot");
    if (badge) badge.style.display = isSel ? "inline" : "none";
  });
}

export function renderUniqueThemesGrid() {
  const grid = document.getElementById("uniqueThemesGrid");
  if (!grid) return;

  if (grid.children.length === UNIQUE_THEMES.length) {
    syncUniqueThemeCardSelection(grid);
    grid.querySelectorAll("video").forEach((v) => {
      if (v.paused) v.play().catch(() => {});
    });
    return;
  }

  grid.innerHTML = "";
  UNIQUE_THEMES.forEach((t) => {
    const isSelected = draftUniqueTheme === t.id;
    const card = document.createElement("div");
    card.className = "utheme-card" + (isSelected ? " active" : "");
    card.setAttribute("data-theme-id", t.id);

    const rawThumb = t.id ? `/theme_media/${t.id}.jpg` : MASCOT_SRC;
    const rightPreview = t.id
      ? `<video class="utheme-media-vid" src="/theme_media/${t.id}.mp4" autoplay loop muted playsinline preload="metadata"></video>`
      : `<div class="utheme-default-art"></div>`;

    card.innerHTML =
      `<div class="utheme-left">` +
        `<img class="utheme-thumb" src="${rawThumb}" alt="${escapeHtml(t.title)}" />` +
        `<div class="utheme-info">` +
          `<div class="utheme-title">${escapeHtml(t.title)} <span class="utheme-active-dot" style="font-size:10px; color:var(--cyan); display:${isSelected ? "inline" : "none"};">●</span></div>` +
          `<div class="utheme-sub">${escapeHtml(t.sub)}</div>` +
        `</div>` +
      `</div>` +
      `<div class="utheme-media-box">${rightPreview}<div class="utheme-media-fade"></div></div>`;

    const vidEl = card.querySelector("video");
    if (vidEl) {
      vidEl.addEventListener("error", () => { vidEl.style.display = "none"; });
    }

    const imgEl = card.querySelector(".utheme-thumb");
    if (t.id && imgEl) {
      loadTransparentMascot(rawThumb).then((clean) => { imgEl.src = clean; });
    }

    card.addEventListener("click", () => {
      draftUniqueTheme = t.id;
      if (t.palette) {
        const palSel = document.getElementById("cfg_theme");
        if (palSel) palSel.value = t.palette;
        applyTheme(t.palette);
      }
      const dim = Number(document.getElementById("cfg_video_dim")?.value || 55) / 100;
      const sc = Number(document.getElementById("cfg_video_scale")?.value || 100) / 100;
      applyUniqueTheme(t.id, dim, sc);
      syncUniqueThemeCardSelection(grid);
    });
    grid.appendChild(card);
  });
}

export function toggleUniqueThemesPanel() {
  const panel = document.getElementById("uniqueThemesPanel");
  if (!panel) return;
  panel.classList.toggle("open");
  if (panel.classList.contains("open")) {
    renderUniqueThemesGrid();
  } else {
    document.querySelectorAll("#uniqueThemesGrid video").forEach((v) => v.pause());
  }
}

export async function openThemesFolder() {
  try {
    await fetch("/api/themes/open_dir", { method: "POST", headers: apiHeaders(), body: "{}" });
  } catch (e) {}
}

export function initThemeWatchers() {
  const vid = document.getElementById("chatBgVideo");
  const mainEl = document.querySelector(".main");
  if (vid) vid.addEventListener("loadedmetadata", fitChatBgVideo);
  window.addEventListener("resize", fitChatBgVideo);
  if (mainEl && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(fitChatBgVideo).observe(mainEl);
  }
  document.addEventListener("visibilitychange", () => {
    if (!vid || !document.body.classList.contains("has-video-theme")) return;
    if (document.hidden) vid.pause();
    else vid.play().catch(() => {});
  });
}
