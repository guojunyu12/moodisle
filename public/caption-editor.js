import { siteUrl } from "./site-url.js";

const cssUrl = new URL("./caption-editor.css", import.meta.url).href;
const utf8 = new TextEncoder();
const limit = (n, low, high) => Math.max(low, Math.min(high, n));
const rightsFields = [
  "Reference & attribution",
  "Reference license",
  "Commercial use",
  "Changes",
];

// Keep our exported rights fields across another edit of an uploaded PNG.
// Other metadata (including any personal information) stays outside the export.
function uploadedRights(src) {
  const fields = {};
  if (!src.startsWith("data:image/png;base64,")) return fields;
  const raw = atob(src.slice(src.indexOf(",") + 1));
  if (!raw.startsWith("\x89PNG\r\n\x1a\n")) return fields;
  for (let start = 8; start + 12 <= raw.length;) {
    const length =
      raw.charCodeAt(start) * 0x1000000 +
      (raw.charCodeAt(start + 1) << 16) +
      (raw.charCodeAt(start + 2) << 8) +
      raw.charCodeAt(start + 3);
    const end = start + 8 + length;
    if (end + 4 > raw.length) break;
    const type = raw.slice(start + 4, start + 8);
    const content = start + 8;
    start = end + 4;
    if (length > 16384 || (type !== "iTXt" && type !== "tEXt")) continue;
    const record = raw.slice(content, end);
    const keywordEnd = record.indexOf("\0");
    if (keywordEnd < 0) continue;
    const key = record.slice(0, keywordEnd);
    if (!rightsFields.includes(key)) continue;
    if (type === "tEXt") {
      fields[key] = record.slice(keywordEnd + 1);
      continue;
    }
    if (
      record.charCodeAt(keywordEnd + 1) !== 0 ||
      record.charCodeAt(keywordEnd + 2) !== 0
    )
      continue;
    const languageEnd = record.indexOf("\0", keywordEnd + 3);
    if (languageEnd < 0) continue;
    const translationEnd = record.indexOf("\0", languageEnd + 1);
    if (translationEnd < 0) continue;
    const value = record.slice(translationEnd + 1);
    fields[key] = new TextDecoder().decode(
      Uint8Array.from(value, (char) => char.charCodeAt(0)),
    );
  }
  return fields;
}

function sourceMetadata(item) {
  const credit = [
    item.credit || item.attribution || item.author,
    item.source_url,
    item.license_url,
    item.local_license_url &&
      new URL(siteUrl(item.local_license_url), location.origin).href,
  ]
    .filter(Boolean)
    .filter(
      (value, i, values) =>
        !values.slice(0, i).some((other) => other.includes(value)),
    )
    .join(" · ");
  const license =
    typeof item.license === "string"
      ? item.license
      : item.license?.code || item.license?.name;
  const inherited = uploadedRights(item.src);
  const change = "Text added with the Moodisle caption editor.";
  const changes = inherited.Changes || "";
  let commercial = inherited["Commercial use"];
  if (item.commercial != null) {
    commercial = item.commercial
      ? "Source marked for commercial use under its license"
      : "Commercial use not granted by Moodisle";
  }
  return {
    "Reference & attribution": credit || inherited["Reference & attribution"],
    "Reference license": license || inherited["Reference license"],
    "Commercial use": commercial,
    Changes: changes.includes(change)
      ? changes
      : [changes, change].filter(Boolean).join(" "),
  };
}

// Canvas encoders drop image metadata. Write uncompressed UTF-8 iTXt records
// beside the header so metadata readers can find them without decoding pixels.
function textChunk(keyword, value) {
  const content = utf8.encode(keyword + "\0\0\0\0\0" + value);
  const bytes = new Uint8Array(content.length + 12);
  const view = new DataView(bytes.buffer);
  view.setUint32(0, content.length);
  bytes.set(utf8.encode("iTXt"), 4);
  bytes.set(content, 8);
  let crc = 0xffffffff;
  for (const byte of bytes.subarray(4, -4)) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++)
      crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  view.setUint32(bytes.length - 4, (crc ^ 0xffffffff) >>> 0);
  return bytes;
}

async function savePng(canvas, metadata, name) {
  const png = await new Promise((resolve, reject) =>
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error("PNG export failed"))),
      "image/png",
    ),
  );
  const chunks = Object.entries(metadata)
    .filter(([, text]) => text)
    .map(([key, text]) => textChunk(key, text));
  const headerEnd = 8 + 12 + 13; // PNG signature and mandatory, fixed-length IHDR.
  const blob = new Blob(
    [png.slice(0, headerEnd), ...chunks, png.slice(headerEnd)],
    { type: "image/png" },
  );
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download =
    (name || "moodisle").replace(/[^\p{L}\p{N}_. -]/gu, "").slice(0, 60) +
    "-caption.png";
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 60000);
}

function drawCaption(ctx, line) {
  const text = line.text.trim();
  if (!text) return null;
  const { width, height } = ctx.canvas;
  let px = Math.max(1, (Math.min(width, height) * line.size) / 100);
  const font = (n) =>
    `bold ${n}px "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif`;
  ctx.font = font(px);
  const available = width * 0.94;
  const measured = ctx.measureText(text).width;
  px *= Math.min(1, available / Math.max(1, measured + px * 0.15));
  ctx.font = font(px);
  const stroke = (px * line.stroke) / 100;
  const halfW = Math.min(
    width / 2,
    (ctx.measureText(text).width + stroke) / 2 + 1,
  );
  const halfH = Math.min(height / 2, (px * 1.3 + stroke) / 2);
  const x = limit(line.x * width, halfW, width - halfW);
  const y = limit(line.y * height, halfH, height - halfH);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.lineJoin = "round";
  ctx.strokeStyle = "#171715";
  ctx.lineWidth = stroke;
  if (stroke) ctx.strokeText(text, x, y);
  ctx.fillStyle = "#fff";
  ctx.fillText(text, x, y);
  return { x, y, halfW, halfH };
}

export async function openCaptionEditor({ host, t, source, caption }) {
  const image = new Image();
  image.src = source.src.startsWith("data:") ? source.src : siteUrl(source.src);
  await image.decode();
  if (!host.isConnected) return;
  if (!document.querySelector("link[data-caption-style]")) {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = cssUrl;
    css.dataset.captionStyle = "";
    document.head.append(css);
  }

  const dialog = document.createElement("dialog");
  dialog.className = "caption-editor";
  dialog.setAttribute("aria-labelledby", "caption-editor-heading");
  dialog.innerHTML = `<header><h2 id="caption-editor-heading">${t("自由加字", "Caption editor")}</h2>
    <button type="button" class="wb-quiet" data-close autofocus>${t("关闭", "Close")}</button></header>
    <div class="caption-layout"><div class="caption-preview"><div class="caption-frame">
    <canvas tabindex="0" aria-label="${t("配文位置，使用方向键移动选中的文字", "Caption position. Use arrow keys to move the selected text.")}"></canvas></div>
    <small>${t("拖动图上的文字调整位置，或选中文字后在预览上使用方向键。", "Drag a caption to position it, or focus the preview and use the arrow keys.")}</small></div>
    <div class="caption-controls"><label>${t("上方配文", "Top caption")}<input data-line="0" maxlength="48" placeholder="${t("输入第一句", "Enter the first line")}"></label>
    <label>${t("下方配文", "Bottom caption")}<input data-line="1" maxlength="48" placeholder="${t("输入第二句", "Enter the second line")}"></label>
    <fieldset><legend data-line-label></legend>
    <label>${t("字号", "Text size")} <span aria-hidden="true" data-size-value></span><input type="range" data-size min="3" max="18" step="1"></label>
    <label>${t("描边", "Outline")} <span aria-hidden="true" data-stroke-value></span><input type="range" data-stroke min="0" max="18" step="1"></label></fieldset>
    <details data-source><summary>${t("原图与署名", "Source and attribution")}</summary><p></p></details>
    <div class="caption-export"><button type="button" data-export class="wb-primary">${t("下载 PNG", "Download PNG")}</button><small data-pixels></small></div>
    <span role="status" data-caption-status></span></div></div>`;
  host.append(dialog);
  const $ = (selector) => dialog.querySelector(selector);
  const canvas = $("canvas");
  const scale = Math.min(
    1,
    2048 / Math.max(image.naturalWidth, image.naturalHeight),
  );
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const background = document.createElement("canvas");
  background.width = canvas.width;
  background.height = canvas.height;
  background
    .getContext("2d")
    .drawImage(image, 0, 0, canvas.width, canvas.height);
  const ctx = canvas.getContext("2d");
  const metadata = sourceMetadata(source);
  const input = [
    $('.caption-controls [data-line="0"]'),
    $('.caption-controls [data-line="1"]'),
  ];
  const lines = [
    { text: "", x: 0.5, y: 0.13, size: 9, stroke: 10 },
    {
      text: String(caption || "").slice(0, 48),
      x: 0.5,
      y: 0.87,
      size: 9,
      stroke: 10,
    },
  ];
  input[1].value = lines[1].text;
  let active = caption ? 1 : 0,
    drag = null,
    bounds = [];
  const download = $("[data-export]");
  const status = $("[data-caption-status]");
  $("[data-pixels]").textContent = `${canvas.width} × ${canvas.height} px`;
  $("[data-source] p").textContent = [
    source.title,
    metadata["Reference & attribution"],
    metadata["Reference license"],
    source.commercial === false &&
      t("商用请另行核对授权", "Check permission before commercial use"),
  ]
    .filter(Boolean)
    .join(" · ");
  function paint() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(background, 0, 0);
    bounds = lines.map((line) => drawCaption(ctx, line));
    download.disabled = !lines.some((line) => line.text.trim());
  }
  function select(index) {
    active = index;
    input.forEach((field, i) =>
      field.closest("label").classList.toggle("caption-selected", i === index),
    );
    $("[data-line-label]").textContent = index
      ? t("下方文字样式", "Bottom caption style")
      : t("上方文字样式", "Top caption style");
    for (const key of ["size", "stroke"]) {
      $(`[data-${key}]`).value = lines[active][key];
      $(`[data-${key}-value]`).textContent = lines[active][key] + "%";
    }
  }
  input.forEach((field, i) => {
    field.onfocus = () => select(i);
    field.oninput = () => {
      lines[i].text = field.value;
      status.textContent = "";
      paint();
    };
  });
  for (const key of ["size", "stroke"]) {
    const range = $(`[data-${key}]`);
    range.oninput = () => {
      lines[active][key] = Number(range.value);
      $(`[data-${key}-value]`).textContent = range.value + "%";
      paint();
    };
  }
  function point(event) {
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((event.clientX - rect.left) * canvas.width) / rect.width,
      y: ((event.clientY - rect.top) * canvas.height) / rect.height,
    };
  }
  function move(x, y) {
    lines[active].x = limit(x / canvas.width, 0, 1);
    lines[active].y = limit(y / canvas.height, 0, 1);
    paint();
  }
  canvas.onpointerdown = (event) => {
    if (drag || event.button !== 0) return;
    const { x, y } = point(event);
    const pad = (8 * canvas.width) / canvas.getBoundingClientRect().width;
    const hit = [active, 1 - active].find(
      (i) =>
        bounds[i] &&
        Math.abs(bounds[i].x - x) <= bounds[i].halfW + pad &&
        Math.abs(bounds[i].y - y) <= bounds[i].halfH + pad,
    );
    if (hit == null) return;
    select(hit);
    canvas.focus({ preventScroll: true });
    drag = {
      id: event.pointerId,
      dx: bounds[hit].x - x,
      dy: bounds[hit].y - y,
    };
    canvas.setPointerCapture(event.pointerId);
  };
  canvas.onpointermove = (event) => {
    if (drag?.id !== event.pointerId) return;
    const { x, y } = point(event);
    move(x + drag.dx, y + drag.dy);
  };
  canvas.onlostpointercapture = () => {
    drag = null;
  };
  canvas.onkeydown = (event) => {
    const delta = {
      ArrowLeft: [-1, 0],
      ArrowRight: [1, 0],
      ArrowUp: [0, -1],
      ArrowDown: [0, 1],
    }[event.key];
    if (!delta || !bounds[active]) return;
    event.preventDefault();
    const step =
      (event.shiftKey ? 0.05 : 0.01) * Math.min(canvas.width, canvas.height);
    move(
      bounds[active].x + delta[0] * step,
      bounds[active].y + delta[1] * step,
    );
  };
  download.onclick = async () => {
    download.disabled = true;
    try {
      await savePng(canvas, metadata, source.title);
      status.textContent = t("PNG 已导出", "PNG exported");
    } catch {
      status.textContent = t("导出失败，请重试。", "Export failed. Try again.");
    } finally {
      download.disabled = !lines.some((line) => line.text.trim());
    }
  };
  $("[data-close]").onclick = () => dialog.close();
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  select(active);
  paint();
  dialog.showModal();
}
