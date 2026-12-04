import { appPath, siteUrl } from "./site-url.js";
import { footerMarkup, initQuickSearch } from "./shell.js";
import { showFavoriteFolderAction, clearFavoriteFolderAction } from "./quick-file.js";
import { galleryTile, stopGifPreview } from "./gif-preview.js";
const root = document.querySelector("#main"),
  header = document.querySelector("#header"),
  footer = document.querySelector("#footer");
const dict = {
  all: ["全部", "All"],
  mood: ["情绪反应", "Feelings"],
  work: ["上班日常", "At work"],
  chat: ["聊天必备", "Chat"],
  life: ["日常生活", "Everyday"],
};
const menu = [
  ["/memes", "表情包大全", "Explore"],
  ["/trending", "热梗榜", "Trending"],
  ["/generate", "做表情包", "Create"],
  ["/match", "文章配图", "Illustrate"],
  ["/about", "产品介绍", "About"],
  ["/pricing", "价格", "Plans"],
];
const strokes = {
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.8 4.8"/>',
  chevron: '<path d="m9 5 7 7-7 7"/>',
  smile:
    '<circle cx="12" cy="12" r="9"/><path d="M8 14s1 3 4 3 4-3 4-3M8.5 9h.01m7 0h.01"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
  work: '<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V5q0-2 2-2h4q2 0 2 2v2M3 12q9 5 18 0"/>',
  chat: '<path d="M21 11a9 8 0 0 1-13 7l-5 2 1-5a9 8 0 1 1 17-4Z"/><path d="M8 11h.01m4 0h.01m4 0h.01"/>',
  life: '<path d="M3 8h14v7a6 6 0 0 1-6 6H9a6 6 0 0 1-6-6zm14 1h2a3 3 0 0 1 0 6h-2M6 3v2m4-2v2m4-2v2"/>',
  heart:
    '<path d="M20.5 4.8a5 5 0 0 0-7.2 0L12 6.1l-1.3-1.3a5 5 0 1 0-7.2 7.1L12 20.5l8.5-8.6a5 5 0 0 0 0-7.1Z"/>',
  sort: '<path d="M4 5h16M4 11h11M4 17h6"/>',
  spark:
    '<path d="m12 3 2.1 6.2L20 12l-5.9 2.5L12 21l-2.2-6.5L4 12l5.8-2.8zM19 2v4m-2-2h4"/>',
  pen: '<path d="m4 15 10-10 5 5L9 20l-6 1zM13 6l5 5"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  flame:
    '<path d="M12 2s2 6 5 8c2-1 2-3 2-3s5 10-2 14c-10 5-18-6-9-13 0 4 1 5 2 5 3-3 3-6 2-11Z"/>',
};
const icon = (k) =>
  `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${strokes[k] || ""}</svg>`;
const e = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
let lang = "en",
  currentUser = null,
  catalogStats = {},
  catalogRequest,
  initialSession,
  paymentsEnabled = false,
  items = [],
  favorites = new Set(),
  renderId = 0,
  toastTimer,
  activeDialog = null;
// The browser has already switched entries when popstate fires. Keep the departing
// list's last position in memory until that entry is visited again.
const departedLists = new Map();
let saveListPosition = null, listSequence = 0;

function beginListHistory(view) {
  if (!view.isConnected) return null;
  const route = location.pathname + location.search, owner = currentUser?.id ?? null;
  const stored = history.state?.galleryList;
  const saved = stored && stored.route === route && stored.owner === owner
    ? departedLists.get(stored.key) || stored : null;
  const key = saved?.key || (performance.timeOrigin + "-" + ++listSequence);
  const entry = { key, route, owner };
  history.replaceState({ ...history.state, galleryList: saved || entry }, "");
  departedLists.delete(key);
  saveListPosition = trigger => {
    if (!view.isConnected || !view.hasAttribute("data-list-count") || owner !== (currentUser?.id ?? null)) return;
    const link = (trigger || document.activeElement)?.closest?.("[data-results] .mcard a[data-nav]");
    const position = { ...entry, count: Number(view.dataset.listCount), y: window.scrollY };
    if (link && view.contains(link)) {
      position.href = link.getAttribute("href");
      position.titleLink = link.classList.contains("card-title");
      position.top = link.getBoundingClientRect().top;
      position.card = Array.from(view.querySelectorAll("[data-results] .mcard")).indexOf(link.closest(".mcard"));
    }
    if (history.state?.galleryList?.key === key) {
      history.replaceState({ ...history.state, galleryList: position }, "");
    } else {
      departedLists.set(key, position);
      if (departedLists.size > 20) departedLists.delete(departedLists.keys().next().value);
    }
  };
  return saved;
}
const t = (z, n) => (lang === "en" ? n : z);
function safePath(path) {
  return typeof path === "string" &&
    path.startsWith("/") &&
    !path.startsWith("//") &&
    !path.includes("\\")
    ? path
    : "/";
}
const href = (path) =>
  siteUrl(lang === "zh" ? "/zh" + (safePath(path) === "/" ? "" : safePath(path)) : safePath(path));
const currentRoute = () =>
  (appPath().replace(/^\/(?:zh|en)(?=\/|$)/, "") || "/") +
  location.search;
function pathToLogin(register = false) {
  const route = currentRoute(), query = new URLSearchParams();
  if (register) query.set("mode", "register");
  if (route.split("?")[0] === "/login") {
    const next = new URLSearchParams(location.search).get("next");
    if (next) query.set("next", safePath(next));
  } else if (!register) query.set("next", route);
  return "/login" + (query.size ? "?" + query : "");
}
const favoriteKey = "moodisle:save:" + siteUrl("/");
const savingFavorites = new Set();
let tabFavorite = null;
function storeFavoriteIntent(value) {
  tabFavorite = value;
  try {
    if (value) sessionStorage.setItem(favoriteKey, JSON.stringify(value));
    else sessionStorage.removeItem(favoriteKey);
  } catch { /* Email sign-in can still continue in this document. */ }
}
function readFavoriteIntent() {
  try { return JSON.parse(sessionStorage.getItem(favoriteKey)) || tabFavorite; }
  catch { return tabFavorite; }
}
function beginFavoriteLogin(button) {
  const id = button.dataset.fav, route = currentRoute();
  const token = Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2, "0")).join("");
  const marked = route + (location.search ? "&" : "?") + "save_intent=" + token;
  // OAuth bounds the return URL length. Keep a long search in this tab.
  const next = /^\/[a-z0-9/_?=&%.+~-]{0,800}$/i.test(marked)
    ? marked : "/meme/" + encodeURIComponent(id) + "?save_intent=" + token;
  storeFavoriteIntent({ id, name: button.dataset.name, folderable: !button.hasAttribute("data-private"),
    lang, original: route + location.hash, next, token, expires: Date.now() + 10 * 60 * 1000 });
  navigate("/login?" + new URLSearchParams({ next }));
}
function favoriteRoute(page) {
  const intent = readFavoriteIntent(), params = new URLSearchParams(location.search);
  const login = page === "login", route = currentRoute();
  const matches = intent && intent.lang === lang && intent.next === (login ? params.get("next") : route);
  const valid = matches && intent.expires > Date.now() && !params.has("auth_error");
  if (valid && login) {
    return { login: {
      subtitle: intent.name ? t("登录后，帮你收藏「" + intent.name + "」。", "Sign in to save “" + intent.name + "”.")
        : t("登录后，帮你收藏刚才选中的表情。", "Sign in to save the sticker you selected."),
      confirmed(userId) {
        const pending = readFavoriteIntent();
        if (userId && pending?.token === intent.token && pending.expires > Date.now())
          storeFavoriteIntent({ ...pending, userId });
      },
    } };
  }
  if (intent) storeFavoriteIntent(null);
  if (!login && params.has("save_intent")) {
    const proof = /^#save-account=([a-f0-9]{64})$/.exec(location.hash)?.[1];
    params.delete("save_intent");
    const clean = matches ? intent.original : route.split("?")[0] + (params.size ? "?" + params : "");
    history.replaceState(history.state, "", href(clean));
    if (valid && (intent.userId || proof)) return { save: intent, proof };
  }
  return {};
}
async function matchesFavoriteAccount(intent, proof, userId) {
  if (intent.userId) return intent.userId === userId;
  if (!proof || !crypto.subtle) return false;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(intent.token + ":" + userId));
  return Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2, "0")).join("") === proof;
}
const trCat = (c) => (dict[c] ? t(...dict[c]) : c);
const titleOf = (v) =>
  (lang === "en" ? v.title_en : null) || v.title || v.caption || v.id;
const tagsOf = (v) =>
  (lang === "en" && v.tags_en?.length ? v.tags_en : v.tags) || [];
const sceneOf = (v) => (lang === "en" ? v.scene_en : v.scene) || "";
const mediaSrc = (s) => (typeof s === "string" && /^\/(?!\/)/.test(s) ? siteUrl(s) : "");
function notify(message) {
  let bar = document.querySelector("#toast");
  bar.textContent = String(message);
  bar.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => bar.classList.remove("show"), 3200);
}
async function api(path, options = {}) {
  const init = {
    ...options,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...options.headers },
  };
  if (
    init.body &&
    typeof init.body === "object" &&
    !(init.body instanceof FormData)
  ) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  const response = await fetch(siteUrl(path), init);
  const body = await response.text();
  let data = {};
  try {
    data = body ? JSON.parse(body) : {};
  } catch {
    if (response.ok)
      throw new Error(
        t("服务返回了意外格式", "Unexpected response from server"),
      );
  }
  if (!response.ok) {
    let err = new Error(
      data.error?.message ||
        data.error ||
        data.message ||
        "HTTP " + response.status,
    );
    err.status = response.status;
    throw err;
  }
  return data;
}
async function refreshUser() {
  const session = await api("/api/me");
  if (currentUser && currentUser.id !== session.user?.id) {
    clearFavoriteFolderAction();
    storeFavoriteIntent(null);
    const { clearPrivateDrafts } = await import("./workbench.js");
    clearPrivateDrafts();
  }
  currentUser = session.user || null;
  paymentsEnabled = !!session.capabilities?.payments;
  if (currentUser) {
    const r = await api("/api/favorites");
    favorites = new Set(
      (r.items || []).map((o) => (typeof o === "string" ? o : o.id)),
    );
  } else favorites.clear();
  drawShell();
  return currentUser;
}
function navigate(input, replace = false, trigger = null) {
  saveListPosition?.(trigger);
  saveListPosition = null;
  const path = appPath(safePath(input));
  const loc = /^\/(en|zh)([/?#]|$)/.test(path) ? siteUrl(path) : href(path);
  (replace ? history.replaceState : history.pushState).call(
    history,
    {},
    "",
    loc,
  );
  render();
  window.scrollTo(0, 0);
}
function brand() {
  return `<a data-nav href="${href("/")}" class="brand" aria-label="${t("梗屿首页", "Moodisle home")}"><img src="${siteUrl("/favicon.svg")}" alt=""><strong>梗屿</strong><small>MOODISLE</small></a>`;
}
function drawShell() {
  const route = currentRoute().split("?")[0],
    nav = menu
      .map(
        ([p, z, n]) =>
          `<a data-nav href="${href(p)}" ${route === p ? 'class="on" aria-current="page"' : ""}>${p === "/pricing" && !paymentsEnabled ? t("免费权益", "Free benefits") : t(z, n)}</a>`,
      )
      .join("");
  const langLink =
    lang === "zh"
      ? currentRoute()
      : "/zh" + (currentRoute() === "/" ? "" : currentRoute());
  header.innerHTML = `<div class="bar">${brand()}<nav class="navlinks" aria-label="${t("主导航", "Main navigation")}">${nav}</nav><div class="navtools"><button class="desktop-search" data-search aria-label="${t("站内搜索", "Search")}">${icon("search")}<span>${t("搜表情包、情绪或关键词", "Search reactions")}</span><kbd>⌘ K</kbd></button><a class="lang" href="${e(siteUrl(langLink) + location.hash)}" data-lang>${t("EN", "中文")}</a><a class="navuser" data-nav href="${e(href(currentUser ? "/dashboard?tab=billing" : pathToLogin()))}">${currentUser ? `<span class="user-gem">◆</span> ${e(new Intl.NumberFormat(lang).format(currentUser.credits ?? 0))}` : t("登录", "Sign in")}</a>${currentUser ? `<details class="account-drop"><summary aria-label="${t("账户菜单", "Account menu")}">${e((currentUser.name || currentUser.email || "U").slice(0, 1))}</summary><div><strong>${e(currentUser.name || "")}</strong><small>${e(currentUser.email || "")}</small><a data-nav href="${href("/dashboard")}">${t("控制台", "Dashboard")}</a><a data-nav href="${href("/library")}">${t("我的图库", "My library")}</a><a data-nav href="${href("/library?tab=folders")}">${t("我的素材夹", "My folders")}</a><a data-nav href="${href("/pricing")}">${paymentsEnabled ? t("升级套餐", "View plans") : t("免费权益", "Free benefits")}</a><button data-exit>${t("退出登录", "Sign out")}</button></div></details>` : `<a class="header-signup" data-nav href="${e(href(pathToLogin(true)))}">${t("注册", "Register")}</a>`}</div></div><nav class="mobilemenu" aria-label="${t("主导航", "Main navigation")}">${nav}</nav>`;
  const mobileNav = header.querySelector(".mobilemenu");
  const currentLink = mobileNav.querySelector('[aria-current="page"]');
  if (mobileNav.clientWidth && currentLink) {
    const clipped = currentLink.getBoundingClientRect().right - mobileNav.getBoundingClientRect().right;
    if (clipped > 0) mobileNav.scrollLeft += clipped + 16;
  }
  footer.innerHTML = footerMarkup({ brand, t, e, href, paymentsEnabled });
}
function formSearch(value = "", id = "") {
  return `<form class="searchbox" data-search-form role="search">${icon("search")}<input type="search" ${id ? 'id="' + id + '"' : ""} name="q" value="${e(value)}" maxlength="120" aria-label="${t("搜索表情包", "Search stickers")}" placeholder="${t("搜心情、关键词，或一句想说的话…", "Search a mood, phrase, or reaction…")}"><button class="search-submit">${t("搜一下", "Search")}</button></form>`;
}
const hot = () =>
  `<div class="popular-terms"><span>${t("试试", "Try")}</span>${[
    ["收到", "roger"],
    ["摸鱼", "work"],
    ["无语", "speechless"],
  ]
    .map((a) => {
      let x = t(...a);
      return `<a data-nav href="${href("/search?q=" + encodeURIComponent(x))}"># ${x}</a>`;
    })
    .join("")}</div>`;
function openSearch() {
  stopGifPreview();
  activeDialog?.remove();
  const d = document.createElement("dialog");
  d.className = "dialog quick-dialog";
  d.setAttribute("aria-label", t("站内搜索", "Search"));
  d.innerHTML = `<div class="section-head"><h2>${t("搜表情包", "Find a reaction")}</h2><button data-dialog-close class="iconbtn" aria-label="${t("关闭", "Close")}">${icon("close")}</button></div>${formSearch("", "quick-search")}<div data-quick-controls></div><div data-results aria-live="polite"></div>`;
  document.body.append(d);
  activeDialog = d;
  d.addEventListener(
    "close",
    () => {
      d.remove();
      if (d === activeDialog) activeDialog = null;
    },
    { once: true },
  );
  initQuickSearch(d, { t, e, api, navigate, lang, items, href, loadCatalog });
  d.showModal();
  d.querySelector("input").focus();
}
function galleryCard(v) {
  const id = e(v.id),
    name = e(titleOf(v)),
    cat = trCat(v.category) || t("表情包", "Sticker");
  const actions = `<div class="card-tools"><button type="button" data-copy-image="${e(mediaSrc(v.src))}" data-copy-id="${id}" aria-label="${t("复制图片 ", "Copy image ")}${name}">${t("复制", "Copy")}</button>
    <a href="${siteUrl("/api/v1/memes/" + encodeURIComponent(v.id) + "/download")}" download aria-label="${t("下载 ", "Download ")}${name}">${t("下载", "Download")}</a></div>`;
  const favorite = `<button type="button" class="card-heart" ${favoriteAttributes(v)}>${icon("heart")}</button>`;
  return `<article class="mcard">${galleryTile(v, href("/meme/" + encodeURIComponent(v.id)), titleOf(v), e, t)}<div class="card-foot"><a data-nav class="card-title" href="${href("/meme/" + encodeURIComponent(v.id))}">${name}</a>${favorite}</div><p class="card-sub">${e(cat)}${tagsOf(v)[0] ? " · " + e(tagsOf(v)[0]) : ""}</p>${actions}</article>`;
}
function grid(rows) {
  return `<div class="card-grid">${rows.map(galleryCard).join("")}</div>`;
}
function openReport(id) {
  activeDialog?.remove();
  const form = document.createElement("dialog");
  form.className = "dialog";
  form.innerHTML = `<div class="section-head"><h2>${t("举报此图片", "Report this image")}</h2><button data-dialog-close class="iconbtn" aria-label="${t("关闭", "Close")}">${icon("close")}</button></div><form data-report-form><label>${t("请说明问题", "Describe the issue")}<textarea name="reason" required maxlength="1000" rows="4"></textarea></label><label>${t("联系邮箱（选填）", "Contact email (optional)")}<input type="email" name="contact" maxlength="254"></label><p role="status" class="report-status"></p><button class="btn dark" type="submit">${t("提交举报", "Submit report")}</button></form>`;
  document.body.append(form);
  activeDialog = form;
  form.addEventListener(
    "close",
    () => {
      form.remove();
      if (activeDialog === form) activeDialog = null;
    },
    { once: true },
  );
  form.querySelector("form").onsubmit = async (ev) => {
    ev.preventDefault();
    const submit = ev.submitter;
    submit.disabled = true;
    try {
      const data = Object.fromEntries(new FormData(ev.currentTarget));
      const r = await api("/api/reports", {
        method: "POST",
        body: { ...data, id },
      });
      form.close();
      notify(t("举报已记录，编号 ", "Report recorded: ") + r.reference);
    } catch (err) {
      form.querySelector(".report-status").textContent = err.message;
      submit.disabled = false;
    }
  };
  form.showModal();
}
function publicLink(value) {
  try {
    const u = new URL(value);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : "";
  } catch {
    return "";
  }
}
function rights(v) {
  const l = licenseOf(v);
  if (v.src?.startsWith("/media/"))
    return [t("私人作品", "Private artwork"), l && l !== "private" ? e(l) : ""]
      .filter(Boolean)
      .join(" · ");
  let src = publicLink(v.source_url || v.source),
    license = publicLink(v.license_url);
  return [
    e(v.author || ""),
    v.local_license_url?.startsWith("/assets/imported/")
      ? `<a href="${e(siteUrl(v.local_license_url))}" target="_blank" rel="noreferrer">${t("许可原文", "License text")}</a>`
      : "",
    license
      ? `<a href="${e(license)}" target="_blank" rel="noreferrer">${e(l)}</a>`
      : e(l),
    src
      ? `<a href="${e(src)}" target="_blank" rel="noreferrer">${t("原始来源", "Image source")}</a>`
      : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
function hero() {
  const renders = [
    ["clockout-cat", "下班咯", "Clocking out", "a"],
    ["roger-pigeon", "收到！", "Roger that!", "b"],
  ];
  return `<section class="home-hero"><div class="hero-left"><h1>${t("搜点表情，<br><em>给心情加戏。</em>", "Find a face<br><em>for the feeling.</em>")}</h1><p>${t("找一张适合聊天的梗图、动图或照片，也可以加上自己的配文。", "Find a sticker, GIF or photo for the conversation, or add a caption of your own.")}</p>${formSearch()}${hot()}</div><div class="hero-art">${renders.map(([id, z, n, k]) => `<a data-nav class="artprint art-${k}" href="${href("/meme/" + id)}" aria-label="${t(z, n)}"><i class="tape"></i><img src="${siteUrl("/assets/" + id + ".webp")}" alt="${t(z, n)}"><figcaption>${t(z, n)}</figcaption></a>`).join("")}<span aria-hidden="true" class="burst big">✷</span><span aria-hidden="true" class="burst small">✦</span></div></section>`;
}
function licenseOf(v) {
  if (typeof v.license === "object")
    return v.license?.code || v.license?.name || "";
  return v.license || "";
}
async function detail(view, id, loaded) {
  const v = loaded || await api("/api/v1/memes/" + encodeURIComponent(id)),
    name = titleOf(v);
  const download = siteUrl("/api/v1/memes/" + encodeURIComponent(id) + "/download"),
    ref = "/generate?ref=" + encodeURIComponent(id);
  view.innerHTML = `<div class="crumb"><a data-nav href="${href("/memes")}">${t("表情包图库", "Sticker library")}</a>${icon("chevron")}${e(name)}</div><section class="detail"><div class="detail-img"><img src="${e(mediaSrc(v.src))}" alt="${e(name)}"></div><div class="detail-info"><p class="muted">${e(trCat(v.category) || t("我的作品", "My creation"))} · ${e({ gif: "GIF", emoji: "Emoji", photo: t("实拍照片", "Photo"), artwork: t("艺术作品", "Artwork") }[v.kind] || t("表情包", "Sticker"))}</p><h1>${e(name)}</h1>${sceneOf(v) ? `<p>${e(sceneOf(v))}</p>` : ""}<div class="chips">${tagsOf(
    v,
  )
    .slice(0, 6)
    .map(
      (tag) =>
        `<a data-nav class="chip" href="${href("/tag/" + encodeURIComponent(tag))}"># ${e(tag)}</a>`,
    )
    .join(
      "",
    )}</div><div class="detail-actions"><a data-nav class="btn dark" href="${href(ref)}">${icon("spark")}${t("做同款", "Remix")}</a><a class="btn light" href="${download}" download>${icon("download")}${t("下载", "Download")}</a><button class="btn light" data-copy-image="${e(mediaSrc(v.src))}" data-copy-id="${e(v.id)}">${t("复制图片", "Copy image")}</button><button class="iconbtn card-heart" ${favoriteAttributes(v)}>${icon("heart")}</button></div><div class="detail-secondary"><button data-copy-link>${t("复制链接", "Copy link")}</button><button data-copy-md data-md-src="${e(mediaSrc(v.src))}" data-md-title="${e(name)}" data-credit="${e(v.attribution_required ? v.credit || v.author || "" : "")}">${t("复制 Markdown", "Copy Markdown")}</button></div><div class="license-note">${e(v.width || "–")} × ${e(v.height || "–")} · ${rights(v)}${v.attribution ? " · " + e(v.attribution) : ""} ${!v.src.startsWith("/media/") ? `<button class="report-link" data-report="${e(id)}">${t("举报图片", "Report image")}</button>` : ""}</div></div></section>`;
  let related = items
    .filter((o) => o.id !== id && o.category === v.category)
    .slice(0, 4);
  if (related.length)
    view.innerHTML += `<section class="shelf-after"><div class="section-head"><h2>${t("同类表情", "More like this")}</h2></div>${grid(related)}</section>`;
  return name;
}
async function render() {
  stopGifPreview();
  saveListPosition?.();
  saveListPosition = null;
  clearFavoriteFolderAction();
  const ticket = ++renderId;
  if (activeDialog?.open) activeDialog.close();
  lang = /^\/zh(?:\/|$)/.test(appPath()) ? "zh" : "en";
  const favorite = favoriteRoute(currentRoute().split("?")[0] === "/login" ? "login" : "");
  const parts = appPath().split("/").filter(Boolean);
  if (["en", "zh"].includes(parts[0])) parts.shift();
  document.documentElement.lang = lang === "en" ? "en" : "zh-CN";
  const page = parts[0] || "",
    path = "/" + parts.join("/");
  const p = new URLSearchParams(location.search);
  drawShell();
  const view = document.createElement("div");
  root.replaceChildren(view);
  view.innerHTML = '<div class="loading"><span></span></div>';
  try {
    let title = "";
    const needsCatalog = ["memes", "search", "tag", "c", "meme", "trending", "generate", "licensing"].includes(page)
      || (page === "guides" && parts.length > 1) || (!page && p.size > 0);
    const home = !page && !p.size;
    if (!home || favorite.save) {
      await Promise.all([initialSession, needsCatalog ? loadCatalog() : undefined]);
      if (ticket !== renderId) return;
    }
    if (
      ["", "memes", "search", "tag", "c", "meme", "trending"].includes(page)
    ) {
      const { renderDiscovery } = await import("./discovery.js");
      title = await renderDiscovery({
        view,
        page,
        path,
        params: p,
        lang,
        parts,
        items,
        catalogStats,
        api,
        t,
        e,
        href,
        icon,
        grid,
        galleryCard,
        formSearch,
        hero,
        rights,
        detail,
        navigate,
        beginListHistory,
        get user() { return currentUser; },
        initialSession,
      });
    } else if (
      [
        "generate",
        "match",
        "login",
        "library",
        "dashboard",
        "pricing",
      ].includes(page)
    ) {
      const { renderWorkbench } = await import("./workbench.js");
      await renderWorkbench({
        page,
        root: view,
        lang,
        params: p,
        api,
        navigate,
        notify,
        refreshUser,
        favoriteLogin: favorite.login,
        user: currentUser,
        items,
      });
      title = view.querySelector("h1")?.textContent || "Moodisle";
    } else if (
      [
        "about",
        "licensing",
        "guides",
        "dmca",
        "terms",
        "privacy",
        "refund",
        "contact",
      ].includes(page)
    ) {
      const { renderHelp } = await import("./help.js");
      title = await renderHelp({
        view,
        page,
        parts,
        params: p,
        lang,
        t,
        e,
        href,
        api,
        grid,
        items,
      });
    } else {
      title = t("页面不存在", "Page not found");
      view.innerHTML = `<div class="blank"><h1>${title}</h1><a data-nav class="btn dark" href="${href("/")}">${t("回首页", "Home")}</a></div>`;
    }
    if (ticket === renderId) {
      document.title = title + (page ? " · Moodisle" : "");
      if (favorite.save && currentUser) {
        const owner = currentUser.id;
        const belongs = await matchesFavoriteAccount(favorite.save, favorite.proof, owner);
        if (belongs && owner === currentUser?.id && ticket === renderId && favorite.save.expires > Date.now()) {
          await changeFavorite(favorite.save, false, null, true);
        }
      }
      if (location.hash)
        document
          .getElementById(decodeURIComponent(location.hash.slice(1)))
          ?.scrollIntoView();
    }
  } catch (err) {
    if (ticket === renderId)
      view.innerHTML = `<div class="blank"><h1>${t("暂时无法打开这个页面", "This page is unavailable")}</h1><p>${e(err.message)}</p><a class="btn light" data-nav href="${href("/")}">${t("回到首页", "Go home")}</a></div>`;
  }
}
function favoriteLabel(saved) {
  return saved ? t("取消收藏", "Remove from favorites") : t("收藏", "Save");
}
function favoriteAttributes(item) {
  const saved = favorites.has(item.id), name = e(titleOf(item)), label = favoriteLabel(saved);
  return `data-fav="${e(item.id)}" data-name="${name}" ${item.src?.startsWith("/media/") ? "data-private" : ""} title="${label}" aria-label="${label} ${name}" aria-pressed="${saved}"`;
}
function favoriteButtons(id) {
  return Array.from(document.querySelectorAll("[data-fav]")).filter(button => button.dataset.fav === id);
}
function toggleFavorite(btn) {
  if (btn.getAttribute("aria-disabled") === "true") return;
  if (!currentUser) return beginFavoriteLogin(btn);
  return changeFavorite({ id: btn.dataset.fav, name: btn.dataset.name, folderable: !btn.hasAttribute("data-private") },
    favorites.has(btn.dataset.fav), btn);
}
async function changeFavorite(item, remove, trigger, resumed = false) {
  const { id, name, folderable } = item, owner = currentUser?.id, ticket = renderId;
  const key = owner + ":" + id;
  if (!owner || savingFavorites.has(key)) return;
  savingFavorites.add(key);
  favoriteButtons(id).forEach(button => button.setAttribute("aria-disabled", "true"));
  try {
    const headers = { "X-Moodisle-Favorite-Owner": String(owner) };
    await api(remove ? "/api/favorites/" + encodeURIComponent(id) : "/api/favorites",
      remove ? { method: "DELETE", headers } : { method: "POST", headers, body: { id } });
    if (currentUser?.id !== owner) return;
    const newlySaved = !remove && !favorites.has(id);
    if (remove) favorites.delete(id);
    else favorites.add(id);
    const label = favoriteLabel(!remove), buttons = favoriteButtons(id);
    for (const button of buttons) {
      button.setAttribute("aria-pressed", String(!remove));
      button.setAttribute("aria-label", label + " " + button.dataset.name);
      button.title = label;
    }
    if (ticket !== renderId) return;
    const heart = trigger?.isConnected && trigger.hasAttribute("data-fav") ? trigger : buttons[0];
    if (newlySaved && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      heart?.querySelector("svg")?.animate?.(
        [{transform: "scale(1)"}, {transform: "scale(1.22)", offset: 0.42}, {transform: "scale(1)"}],
        {id: "favorite-saved", duration: 220, easing: "ease-out"},
      );
    }
    const retry = root.querySelector("[data-favorite-retry]");
    if (retry?.dataset.favoriteRetry === id) retry.remove();
    if (remove) {
      clearFavoriteFolderAction(id);
      notify(t("已取消收藏", "Removed from favorites"));
    } else if (folderable) {
      showFavoriteFolderAction({ id, name, api, t, notify, userId: owner, getUserId: () => currentUser?.id,
        trigger: heart });
    } else notify(t("已收藏", "Saved to favorites"));
  } catch (err) {
    if (owner !== currentUser?.id || ticket !== renderId) return;
    notify(err.message);
    if (resumed && ![401, 404, 409].includes(err.status) && !root.querySelector("[data-favorite-retry]")) {
      const retry = document.createElement("button");
      retry.className = "btn light";
      retry.dataset.favoriteRetry = id;
      retry.textContent = t("重试收藏", "Retry saving") + (name ? " · " + name : "");
      retry.onclick = () => {
        if (owner === currentUser?.id && ticket === renderId) changeFavorite(item, false, retry, true);
      };
      root.firstElementChild?.prepend(retry);
    }
  } finally {
    savingFavorites.delete(key);
    if (currentUser?.id === owner) favoriteButtons(id).forEach(button => button.removeAttribute("aria-disabled"));
  }
}
async function copyImage(src) {
  const data = await (await fetch(src)).blob();
  const img = await createImageBitmap(data);
  const c = document.createElement("canvas");
  c.width = img.width;
  c.height = img.height;
  c.getContext("2d").drawImage(img, 0, 0);
  img.close();
  return await new Promise((resolve, reject) =>
    c.toBlob(
      (b) => (b ? resolve(b) : reject(new Error("PNG export failed"))),
      "image/png",
    ),
  );
}
document.addEventListener("click", async (ev) => {
  const el = ev.target.closest("a,button");
  if (!el) return;
  if (ev.button !== 0 || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey)
    return;
  if (el.matches("[data-lang]")) return;
  if (el.matches("[data-nav]")) {
    ev.preventDefault();
    const u = new URL(el.href);
    navigate(u.pathname + u.search + u.hash, false, el);
    return;
  }
  if (el.hasAttribute("data-exit")) {
    await api("/api/logout", { method: "POST", body: {} });
    await refreshUser();
    navigate("/");
    return;
  }
  if (el.hasAttribute("data-report")) {
    openReport(el.dataset.report);
    return;
  }
  if (el.hasAttribute("data-search")) {
    openSearch();
    return;
  }
  if (el.hasAttribute("data-dialog-close")) {
    activeDialog?.close();
    return;
  }
  if (el.hasAttribute("data-fav")) {
    await toggleFavorite(el);
    return;
  }
  try {
    if (el.hasAttribute("data-copy-link") || el.hasAttribute("data-copy-md")) {
      const md = el.hasAttribute("data-copy-md");
      await navigator.clipboard.writeText(
        md
          ? "![" +
              el.dataset.mdTitle
                .replaceAll("\\", "\\\\")
                .replaceAll("[", "\\[")
                .replaceAll("]", "\\]") +
              "](" +
              new URL(el.dataset.mdSrc, location.origin).href +
              ")" +
              (el.dataset.credit ? "\n\n" + el.dataset.credit : "")
          : location.href,
      );
      notify(t("已复制", "Copied"));
    } else if (el.hasAttribute("data-copy-image")) {
      if (!window.ClipboardItem) throw new Error();
      await navigator.clipboard.write([
        new ClipboardItem({ "image/png": copyImage(el.dataset.copyImage) }),
      ]);
      if (el.dataset.copyId)
        api("/api/sticker-copy", {
          method: "POST",
          body: { id: el.dataset.copyId },
        }).catch(() => {});
      notify(t("已复制图片", "Image copied"));
    }
  } catch {
    notify(
      t(
        "浏览器未允许复制，可使用下载。",
        "Clipboard unavailable. Use Download instead.",
      ),
    );
  }
});
document.addEventListener("submit", (ev) => {
  if (!ev.target.matches("[data-search-form]")) return;
  ev.preventDefault();
  const term = new FormData(ev.target).get("q").trim();
  const query = ev.target.hasAttribute("data-keep-filters")
    ? new URLSearchParams(location.search)
    : new URLSearchParams();
  query.delete("offset");
  if (term) query.set("q", term);
  else query.delete("q");
  const destination = query.size ? "/search?" + query : ev.target.hasAttribute("data-keep-filters") ? "/search" : "/memes";
  navigate(destination);
});
document.addEventListener("change", (ev) => {
  if (ev.target.matches("[data-sort]")) {
    let p = new URLSearchParams(location.search);
    p.set("sort", ev.target.value);
    p.delete("offset");
    navigate(qurl(currentRoute().split("?")[0] || "/", p));
  }
});
document.addEventListener("keydown", (ev) => {
  if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "k") {
    ev.preventDefault();
    openSearch();
  }
});
window.addEventListener("popstate", render);
window.addEventListener("pagehide", () => saveListPosition?.());
function loadCatalog() {
  catalogRequest ??= api("/browse-index.json").then(catalog => {
    items = catalog.items;
    catalogStats = {
      total: catalog.total, verified: catalog.verified, collections: catalog.collections,
      emptyReferenceCollections: catalog.empty_reference_collections || [],
    };
    return items;
  }).catch(() => {
    catalogRequest = undefined;
    return items;
  });
  return catalogRequest;
}
async function start() {
  lang = /^\/zh(?:\/|$)/.test(appPath()) ? "zh" : "en";
  drawShell();
  initialSession = refreshUser().catch(() => {});
  await render();
}
start();
