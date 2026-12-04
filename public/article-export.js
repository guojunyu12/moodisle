import { siteUrl } from "./site-url.js";

const escape = value => String(value ?? "").replace(/[&<>"']/g, c => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[c]);
const tr = (lang, zh, en) => lang === "en" ? en : zh;
const splitLines = text => String(text || "").split(/\r\n|[\n\r\v\f\u001c-\u001e\u0085\u2028\u2029]/);

function webUrl(value) {
  try {
    const url = new URL(value);
    return /^(https?:)$/.test(url.protocol) && !url.username && !url.password ? url.href : "";
  } catch { return ""; }
}
function imageUrl(src) {
  if (typeof src !== "string" || !src.startsWith("/assets/")) return "";
  const url = new URL(siteUrl(src), location.origin);
  return url.origin === location.origin && url.pathname.startsWith(siteUrl("/assets/")) ? url.href : "";
}

// Render only recognized inline tokens. HTML supplied in an article stays literal text.
function inline(value, plain = false) {
  const token = /`([^`]+)`|\*\*([^*]+)\*\*|__([^_]+)__|\*([^*]+)\*|(!?)\[([^\]]*)\]\(([^\s)]+)\)|<(https?:\/\/[^\s>]+)>/gi;
  let result = "", offset = 0;
  const text = plain ? String : escape;
  for (const match of value.matchAll(token)) {
    result += text(value.slice(offset, match.index));
    offset = match.index + match[0].length;
    if (match[1]) result += plain ? match[1] : "<code>" + escape(match[1]) + "</code>";
    else if (match[2] || match[3]) result += plain ? match[2] || match[3] : "<strong>" + escape(match[2] || match[3]) + "</strong>";
    else if (match[4]) result += plain ? match[4] : "<em>" + escape(match[4]) + "</em>";
    else {
      const href = webUrl(match[7] || match[8]);
      const label = match[6] || match[8] || href;
      result += plain || !href ? text(label) : '<a style="color:#266457;text-decoration:underline" href="' + escape(href) + '">' + escape(label) + "</a>";
    }
  }
  return result + text(value.slice(offset));
}

function imageBlock(item, lang) {
  return {kind: "image", src: imageUrl(item.src), text: (lang === "en" && item.title_en) || item.title || "",
    credit: item.attribution_required ? String(item.credit || [item.author, item.license, item.source_url, item.license_url].filter(Boolean).join(" · ")) : ""};
}

function blocksFor(record, lang) {
  const blocks = [], placements = new Map(), oldImages = new Map();
  const legacy = typeof record.article !== "string";
  for (const p of record.placements || []) {
    placements.set(p.paragraph, p.image);
    oldImages.set(p.image.src, p.image);
  }
  let fence = "", legacyCredit = "";
  splitLines(legacy ? record.markdown : record.article).forEach((line, index) => {
    const trimmed = line.trim();
    const marker = trimmed.match(/^(`{3,}|~{3,})/);
    if (marker && (!fence || marker[1][0] === fence[0] && marker[1].length >= fence.length)) {
      fence = fence ? "" : marker[1];
      if (!legacy && placements.has(index)) blocks.push(imageBlock(placements.get(index), lang));
      return;
    }
    if (legacy && trimmed && legacyCredit === trimmed) { legacyCredit = ""; return; }
    if (trimmed || fence) {
      let kind = "p", text = trimmed;
      const head = trimmed.match(/^(#{1,6})\s+(.+)$/);
      const quote = trimmed.match(/^>\s?(.*)$/);
      const list = trimmed.match(/^([-*+]|\d+[.)])\s+(.+)$/);
      const image = trimmed.match(/^!\[((?:\\.|[^\]])*)\]\(([^\s]+)\)$/);
      if (fence) { kind = "code"; text = line || " "; }
      else if (head) { kind = head[1].length === 1 ? "h1" : "h2"; text = head[2]; }
      else if (quote) { kind = "quote"; text = quote[1]; }
      else if (list) { kind = "list"; text = (/^\d/.test(list[1]) ? list[1] : "•") + " " + list[2]; }
      else if (legacy && image) {
        const item = [...oldImages.values()].find(i => {
          try { return new URL(image[2], location.origin).pathname.endsWith(i.src); } catch { return false; }
        });
        if (item) {
          const block = imageBlock(item, lang);
          blocks.push(block); legacyCredit = block.credit;
          return;
        }
      }
      blocks.push({kind, text});
    }
    if (!legacy && placements.has(index)) blocks.push(imageBlock(placements.get(index), lang));
  });
  return blocks;
}

const baseStyle = "margin:0 0 16px;white-space:pre-wrap;overflow-wrap:anywhere;";
function richArticle(blocks) {
  const markup = blocks.map(b => {
    if (b.kind === "image") {
      return '<section style="margin:22px 0">' + (b.src
        ? '<img style="display:block;max-width:100%;height:auto;margin:0 auto" alt="' + escape(b.text) + '" src="' + escape(b.src) + '">'
        : '<p>' + escape(b.text) + '</p>') +
        (b.credit ? '<p style="font-size:12px;color:#595955;line-height:1.5;overflow-wrap:anywhere;margin:5px 0 0">' + inline(b.credit) + '</p>' : '') + '</section>';
    }
    if (b.kind === "h1" || b.kind === "h2")
      return "<" + b.kind + ' style="' + baseStyle + 'line-height:1.45;font-size:' + (b.kind === "h1" ? 24 : 19) + 'px">' + inline(b.text) + "</" + b.kind + ">";
    if (b.kind === "code") return '<pre style="' + baseStyle + 'background:#f4f3ed;padding:6px 10px;font-size:14px">' + escape(b.text) + '</pre>';
    if (b.kind === "quote") return '<blockquote style="' + baseStyle + 'border-left:3px solid #bdaf73;padding-left:12px;color:#56564f">' + inline(b.text) + '</blockquote>';
    return '<p style="' + baseStyle + '">' + inline(b.text) + '</p>';
  }).join("");
  return '<section style="color:#242620;font-size:16px;line-height:1.85;text-align:left">' + markup + '</section>';
}

async function copyArticle(preview) {
  const html = preview.innerHTML, plain = preview.innerText;
  try {
    await navigator.clipboard.write([new ClipboardItem({
      "text/html": new Blob([html], {type: "text/html"}),
      "text/plain": new Blob([plain], {type: "text/plain"}),
    })]);
    return true;
  } catch {
    const selection = window.getSelection(), range = document.createRange();
    range.selectNodeContents(preview);
    selection.removeAllRanges();
    selection.addRange(range);
    try {
      const copied = document.execCommand("copy");
      if (copied) selection.removeAllRanges();
      return copied;
    } catch { return false; }
  }
}

const WIDTH = 750, HEIGHT = 1000, PAD = 52, EDGE = 924, AREA = WIDTH - 2 * PAD;
const FAMILY = '"PingFang SC","Microsoft YaHei",system-ui,sans-serif';
const styleFor = {
  h1: [39, 57, 700], h2: [33, 48, 700], p: [27, 43, 400], list: [27, 43, 400],
  quote: [26, 43, 400], code: [23, 35, 400], credit: [18, 27, 400],
};
function font(size, weight) { return weight + " " + size + "px " + FAMILY; }

function wrap(ctx, value, width) {
  const lines = [];
  let line = "";
  // Word runs stay together where possible; long URLs and unbroken text continue on the next line.
  for (const token of value.match(/[a-zA-Z0-9'’-]+|\s+|[^\s]/gu) || []) {
    if (ctx.measureText(line + token).width <= width) { line += token; continue; }
    if (line) { lines.push(line.trimEnd()); line = ""; }
    if (ctx.measureText(token).width <= width) { line = token.trimStart(); continue; }
    for (const ch of token) {
      if (line && ctx.measureText(line + ch).width > width) { lines.push(line); line = ""; }
      line += ch;
    }
  }
  if (line || !lines.length) lines.push(line.trimEnd());
  return lines;
}

function paginate(blocks, forced, ctx) {
  const pages = [];
  let rows = [], y = 62;
  function next() {
    if (rows.length) pages.push(rows);
    rows = []; y = 62;
  }
  function textLines(text, kind) {
    const [size, height, weight] = styleFor[kind];
    ctx.font = font(size, weight);
    for (const line of wrap(ctx, text, AREA)) {
      if (y + height > EDGE) next();
      rows.push({kind, text: line, y, size, weight});
      y += height;
    }
  }
  blocks.forEach((b, i) => {
    if (forced.has(i)) next();
    if (b.kind === "image") {
      const credit = b.credit.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, "$1 ($2)");
      const creditText = inline(credit, true);
      ctx.font = font(styleFor.credit[0], styleFor.credit[2]);
      const creditHeight = creditText ? wrap(ctx, creditText, AREA).length * styleFor.credit[1] : 0;
      if (y + 275 + creditHeight > EDGE) next();
      rows.push({kind: "image", block: b, y}); y += 275;
      if (creditText) textLines(creditText, "credit");
    } else textLines(b.kind === "code" ? b.text : inline(b.text, true), b.kind);
    y += b.kind === "code" ? 2 : 13;
  });
  next();
  return pages;
}

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(AREA / img.naturalWidth, 262 / img.naturalHeight);
      const frame = document.createElement("canvas");
      frame.width = Math.max(1, Math.round(img.naturalWidth * scale));
      frame.height = Math.max(1, Math.round(img.naturalHeight * scale));
      frame.getContext("2d").drawImage(img, 0, 0, frame.width, frame.height);
      resolve(frame);
    };
    img.onerror = () => reject(new Error("image"));
    img.src = src;
  });
}

async function paint(canvas, rows, title, index, total, lang, images) {
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = index ? "#fffdf5" : "#ffdc68";
  ctx.fillRect(0, 0, WIDTH, HEIGHT);
  ctx.fillStyle = "#22231e";
  ctx.textBaseline = "top";
  if (!index) {
    ctx.font = font(24, 600);
    ctx.fillText("梗屿  MOODISLE", PAD, 62);
    let size = 64, lines;
    do {
      ctx.font = font(size, 700);
      lines = wrap(ctx, title, AREA);
      if (lines.length * size * 1.36 < HEIGHT - 245) break;
      size -= 3;
    } while (size >= 28);
    const y = Math.max(155, (HEIGHT - lines.length * size * 1.36) / 2);
    lines.forEach((line, i) => ctx.fillText(line, PAD, y + i * size * 1.36));
  } else {
    for (const row of rows) {
      if (row.kind === "image") {
        if (!row.block.src) throw new Error(tr(lang, "图片地址不可用", "Image URL unavailable"));
        if (!images.has(row.block.src)) images.set(row.block.src, loadImage(row.block.src));
        const img = await images.get(row.block.src);
        ctx.drawImage(img, (WIDTH - img.width) / 2, row.y + (262 - img.height) / 2);
      } else {
        ctx.font = font(row.size, row.weight);
        ctx.fillStyle = row.kind === "credit" || row.kind === "quote" ? "#57594c" : "#22231e";
        ctx.fillText(row.text, PAD, row.y);
      }
    }
  }
  ctx.fillStyle = "#706c58"; ctx.fillRect(PAD, 945, AREA, 1); ctx.font = font(18, 500);
  ctx.fillText(tr(lang, "文章图文卡", "Article cards"), PAD, 959);
  ctx.textAlign = "right"; ctx.fillText((index + 1) + " / " + total, WIDTH - PAD, 959); ctx.textAlign = "left";
}

const crcTable = Uint32Array.from({length: 256}, (_, n) => {
  for (let i = 0; i < 8; i++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
  return n >>> 0;
});
// Store already-compressed PNG files using the standard ZIP local and central headers.
async function zipPngs(files) {
  const parts = [], directory = [];
  const now = new Date();
  const dosTime = (now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1);
  const dosDate = ((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
  let offset = 0, centralSize = 0;
  for (const {name, blob} of files) {
    const nameBytes = new TextEncoder().encode(name);
    const bytes = new Uint8Array(await blob.arrayBuffer());
    let crc = 0xffffffff;
    for (const byte of bytes) crc = crcTable[(crc ^ byte) & 255] ^ (crc >>> 8);
    crc = (crc ^ 0xffffffff) >>> 0;
    const local = new Uint8Array(30 + nameBytes.length);
    const l = new DataView(local.buffer);
    l.setUint32(0, 0x04034b50, true); l.setUint16(4, 20, true);
    l.setUint16(10, dosTime, true); l.setUint16(12, dosDate, true);
    l.setUint32(14, crc, true); l.setUint32(18, bytes.length, true); l.setUint32(22, bytes.length, true);
    l.setUint16(26, nameBytes.length, true); local.set(nameBytes, 30);
    const central = new Uint8Array(46 + nameBytes.length);
    const c = new DataView(central.buffer);
    c.setUint32(0, 0x02014b50, true); c.setUint16(4, 20, true); c.setUint16(6, 20, true);
    c.setUint16(12, dosTime, true); c.setUint16(14, dosDate, true);
    c.setUint32(16, crc, true); c.setUint32(20, bytes.length, true); c.setUint32(24, bytes.length, true);
    c.setUint16(28, nameBytes.length, true); c.setUint32(42, offset, true); central.set(nameBytes, 46);
    parts.push(local, blob); directory.push(central);
    offset += local.length + bytes.length; centralSize += central.length;
  }
  const end = new Uint8Array(22), view = new DataView(end.buffer);
  view.setUint32(0, 0x06054b50, true); view.setUint16(8, files.length, true); view.setUint16(10, files.length, true);
  view.setUint32(12, centralSize, true); view.setUint32(16, offset, true);
  return new Blob([...parts, ...directory, end], {type: "application/zip"});
}

function canvasBlob(canvas) {
  return new Promise((resolve, reject) => canvas.toBlob(b => b ? resolve(b) : reject(new Error("PNG")), "image/png"));
}
function download(blob, name) {
  const url = URL.createObjectURL(blob), link = document.createElement("a");
  link.href = url; link.download = name; document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

export function openArticleExport(record, lang, initialTab, host) {
  const t = (zh, en) => tr(lang, zh, en);
  if ((host || document).querySelector("dialog.article-export[open]")) return;
  if (!document.querySelector('link[data-article-export-style]')) {
    const link = document.createElement("link");
    link.rel = "stylesheet"; link.href = siteUrl("/article-export.css");
    link.dataset.articleExportStyle = ""; document.head.append(link);
  }
  const blocks = blocksFor(record, lang);
  const firstHeading = blocks.find(b => b.kind === "h1");
  const title = inline(firstHeading?.text || record.title || t("文章配图", "Illustrated article"), true).slice(0, 120);
  const filename = title.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "").trim().slice(0, 48) || "article";
  const dialog = document.createElement("dialog");
  dialog.className = "article-export"; dialog.setAttribute("aria-labelledby", "article-export-title");
  dialog.innerHTML = `<div class="ae-bar"><h2 id="article-export-title">${t("发布与导出","Publish & export")}</h2>
    <button type="button" data-close aria-label="${t("关闭","Close")}">×</button></div>
    <div class="ae-tabs"><button type="button" data-tab="wechat">${t("公众号排版","WeChat article")}</button>
    <button type="button" data-tab="cards">${t("图文卡","Image cards")}</button></div>
    <div data-pane="wechat"><div class="ae-rich-preview" tabindex="0" aria-label="${t("手机图文预览","Mobile article preview")}"></div>
    <div class="ae-actions"><button type="button" class="ae-primary" data-rich>${t("复制到公众号","Copy for WeChat")}</button></div></div>
    <div data-pane="cards" hidden><div class="ae-card-scroll">
      <div class="ae-pages"><button type="button" data-prev aria-label="${t("上一张","Previous card")}">←</button><span data-count></span>
      <button type="button" data-next aria-label="${t("下一张","Next card")}">→</button></div>
      <div class="ae-card-preview" aria-live="off"></div>
      <details class="ae-pagination"><summary>${t("调整分页","Adjust page breaks")}</summary>
      <label>${t("从此段另起一页","Start a new page at")} <select data-break-at></select></label>
      <button type="button" data-break></button></details></div>
      <div class="ae-actions"><button type="button" data-png>${t("下载这一张 PNG","Download this PNG")}</button>
      <button type="button" class="ae-primary" data-zip>${t("下载全部 ZIP","Download all as ZIP")}</button></div></div>
    <p class="ae-status" role="status"></p>`;
  (host || document.body).append(dialog);
  const find = s => dialog.querySelector(s);
  const preview = find(".ae-rich-preview"), frame = find(".ae-card-preview"), picker = find("[data-break-at]");
  const status = find(".ae-status"), breaks = new Set(), images = new Map();
  const meter = document.createElement("canvas").getContext("2d");
  let pages = null, index = 0, busy = false, ready = false, epoch = 0;
  preview.innerHTML = richArticle(blocks);
  function report(message) { status.textContent = message; }
  function canvas() {
    const c = document.createElement("canvas"); c.width = WIDTH; c.height = HEIGHT;
    c.setAttribute("role", "img"); return c;
  }
  function controls() {
    find("[data-prev]").disabled = busy || index === 0;
    find("[data-next]").disabled = busy || index + 1 >= pages.length;
    find("[data-png]").disabled = busy || !ready;
    find("[data-zip]").disabled = busy || !ready;
    picker.disabled = busy || !picker.options.length;
    find("[data-break]").disabled = picker.disabled;
    find("[data-count]").textContent = t(`第 ${index + 1} / ${pages.length} 张`, `Card ${index + 1} of ${pages.length}`);
    find("[data-break]").textContent = breaks.has(Number(picker.value)) ? t("取消此分页","Remove break") : t("在此分页","Add break");
  }
  async function draw() {
    const stamp = ++epoch, pageIndex = index, card = canvas();
    ready = false; controls(); report("");
    card.setAttribute("aria-label", pageIndex === 0 ? title : pages[pageIndex].map(r => r.text || r.block.text).join(" "));
    try {
      await paint(card, pages[pageIndex], title, pageIndex, pages.length, lang, images);
      if (stamp !== epoch || !dialog.isConnected) return;
      frame.replaceChildren(card); ready = true; controls();
    } catch {
      if (stamp !== epoch || !dialog.isConnected) return;
      images.clear(); frame.replaceChildren(); controls();
      report(t("配图未能载入，请重新打开导出预览。", "An image could not load. Reopen the export preview to retry."));
    }
  }
  function repaginate() {
    pages = [[], ...paginate(blocks, breaks, meter)];
    index = Math.min(index, pages.length - 1);
  }
  function selectTab(tab) {
    report("");
    for (const button of dialog.querySelectorAll("[data-tab]")) button.setAttribute("aria-pressed", String(button.dataset.tab === tab));
    for (const pane of dialog.querySelectorAll("[data-pane]")) pane.hidden = pane.dataset.pane !== tab;
    if (tab === "cards") {
      if (!pages) {
        blocks.forEach((b, i) => {
          if (i && b.kind !== "image") picker.add(new Option((i + 1) + " · " + inline(b.text, true).slice(0, 48), String(i)));
        });
        repaginate();
      }
      draw();
    }
  }
  find("[data-rich]").onclick = async () => {
    const ok = await copyArticle(preview);
    if (dialog.isConnected) report(ok
      ? t("已复制图文，可粘贴到公众号草稿。请在草稿预览中核对图片。", "Article copied. Paste into a WeChat draft and check the images in its preview.")
      : t("已选中图文。请用系统复制，然后粘贴到公众号草稿。", "The article is selected. Use your system copy command, then paste into a WeChat draft."));
  };
  find("[data-prev]").onclick = () => { index--; draw(); };
  find("[data-next]").onclick = () => { index++; draw(); };
  picker.onchange = controls;
  find("[data-break]").onclick = () => {
    const i = Number(picker.value);
    if (breaks.has(i)) breaks.delete(i); else breaks.add(i);
    repaginate(); draw();
  };
  async function save(all) {
    if (busy || !ready) return;
    busy = true; controls();
    const total = pages.length;
    try {
      if (all) {
        const files = [], work = canvas();
        for (let i = 0; i < total; i++) {
          if (!dialog.open || !dialog.isConnected) return;
          report(t(`正在导出 ${i + 1} / ${total} 张…`, `Exporting card ${i + 1} of ${total}…`));
          await paint(work, pages[i], title, i, total, lang, images);
          files.push({name: String(i + 1).padStart(String(total).length + 1, "0") + ".png", blob: await canvasBlob(work)});
        }
        const zip = await zipPngs(files);
        if (dialog.open && dialog.isConnected) download(zip, filename + ".zip");
      } else {
        const blob = await canvasBlob(frame.querySelector("canvas"));
        if (dialog.open && dialog.isConnected) download(blob, filename + "-" + (index + 1) + ".png");
      }
      report(t("已开始下载。", "Download started."));
    } catch {
      report(t("导出失败，请重试或逐张下载。", "Export failed. Retry or download one card at a time."));
    } finally { busy = false; if (dialog.isConnected) controls(); }
  }
  find("[data-png]").onclick = () => save(false);
  find("[data-zip]").onclick = () => save(true);
  for (const button of dialog.querySelectorAll("[data-tab]")) button.onclick = () => { if (!busy) selectTab(button.dataset.tab); };
  find("[data-close]").onclick = () => dialog.close();
  dialog.addEventListener("close", () => { ++epoch; images.clear(); dialog.remove(); }, {once: true});
  dialog.showModal();
  selectTab(initialTab === "cards" ? "cards" : "wechat");
}
