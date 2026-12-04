import { siteUrl } from "./site-url.js";

// A list can contain public catalog images and the signed-in user's uploads.
export function gifPosterPath(item) {
  const src = item.src || "";
  if (item.kind !== "gif" && !/\.gif$/i.test(src)) return "";
  if (!/\.(gif|png|webp)$/i.test(src)) return "";
  if (src.startsWith("/assets/")) return "/gif-poster" + src;
  if (src.startsWith("/media/")) return src + "?poster=1";
  return "";
}

export function galleryTile(item, detail, name, e, t) {
  const poster = gifPosterPath(item);
  const safeSrc = /^\/(?!\/)/.test(item.src || "") ? item.src : "";
  const alt = e(name);
  const link = `<a data-nav class="tile" href="${e(detail)}" aria-label="${alt}"><img loading="lazy" src="${e(siteUrl(poster || safeSrc))}" alt="${alt}"></a>`;
  if (!poster) return link;
  const play = t("播放 GIF", "Play GIF"), stop = t("停止 GIF", "Stop GIF");
  return `<div class="gif-preview" data-gif-src="${e(siteUrl(safeSrc))}">${link}
    <button class="gif-toggle" type="button" aria-label="${e(play + " · " + name)}" aria-pressed="false"
      data-play="${e(play)}" data-stop="${e(stop)}" data-title="${alt}">${e(play)}</button>
    <span class="gif-preview-error" role="status" hidden>${t("预览失败，可点图查看详情", "Preview unavailable. Open the image for details.")}</span></div>`;
}

let active;
const motion = matchMedia("(prefers-reduced-motion: reduce)");
const hover = matchMedia("(any-hover: hover)");
const observer = new IntersectionObserver(entries => {
  if (active && entries.some(entry => entry.target === active.tile && !entry.isIntersecting)) stopGifPreview();
});

function label(button, playing) {
  const text = playing ? button.dataset.stop : button.dataset.play;
  button.textContent = text;
  button.setAttribute("aria-label", text + " · " + button.dataset.title);
  button.setAttribute("aria-pressed", String(playing));
}

export function stopGifPreview() {
  if (!active) return;
  const { tile, image, button } = active;
  active = null;
  observer.unobserve(tile);
  image.remove();
  image.removeAttribute("src");
  tile.classList.remove("gif-playing");
  label(button, false);
}

function start(tile, trigger) {
  if (active?.tile === tile) return;
  stopGifPreview();
  const image = new Image(), button = tile.querySelector(".gif-toggle");
  const error = tile.querySelector(".gif-preview-error");
  error.hidden = true;
  image.className = "gif-motion";
  image.alt = "";
  image.onload = () => {
    if (active?.image === image) tile.classList.add("gif-playing");
  };
  image.onerror = () => {
    if (active?.image !== image) return;
    stopGifPreview();
    error.hidden = false;
  };
  active = { tile, image, button, trigger };
  label(button, true);
  tile.querySelector(".tile").append(image);
  observer.observe(tile);
  image.src = tile.dataset.gifSrc;
}

document.addEventListener("pointerover", event => {
  const tile = event.target.closest("[data-gif-src]");
  if (tile && !tile.contains(event.relatedTarget) && event.pointerType !== "touch" && hover.matches && !motion.matches)
    start(tile, "hover");
});
document.addEventListener("pointerout", event => {
  if (active?.trigger === "hover" && active.tile.contains(event.target) && !active.tile.contains(event.relatedTarget))
    stopGifPreview();
});
document.addEventListener("focusin", event => {
  const tile = event.target.closest("[data-gif-src]");
  if (tile && event.target.matches(":focus-visible") && !motion.matches) start(tile, "keyboard");
});
document.addEventListener("focusout", event => {
  if (active && active.trigger !== "hover" && active.tile.contains(event.target) && !active.tile.contains(event.relatedTarget))
    stopGifPreview();
});
document.addEventListener("click", event => {
  const button = event.target.closest(".gif-toggle");
  if (!button) return;
  const tile = button.closest("[data-gif-src]");
  if (active?.tile === tile) stopGifPreview();
  else start(tile, "button");
});
document.addEventListener("visibilitychange", () => { if (document.hidden) stopGifPreview(); });
window.addEventListener("pagehide", stopGifPreview);
motion.addEventListener("change", stopGifPreview);
