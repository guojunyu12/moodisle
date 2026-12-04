import { galleryTile, gifPosterPath } from "./gif-preview.js";
import { siteUrl } from "./site-url.js";
function topTags(items, lang, limit) {
  const hits = new Map();
  for (const item of items) {
    for (const tag of (lang === "en" ? item.tags_en : item.tags) || []) {
      if (tag.length > 24) continue;
      hits.set(tag, (hits.get(tag) || 0) + 1);
    }
  }
  return [...hits.keys()]
    .sort((a, b) => hits.get(b) - hits.get(a))
    .slice(0, limit);
}
export function footerMarkup({ brand, t, e, href, paymentsEnabled }) {
  const cols = [
    [
      t("热门表情", "Topics"),
      [["小猫","cat"],["无语","speechless"],["下班","work"],["收到","roger"],["开心","happy"],["咖啡","coffee"]]
        .map(pair => t(...pair)).map(tag => ["/search?q=" + encodeURIComponent(tag), tag]),
    ],
    [
      t("浏览", "Explore"),
      [
        ["/memes", t("表情包大全", "Sticker library")],
        ["/trending", t("热梗榜", "Trending")],
        ["/memes#trending", t("近期热梗", "Recent memes")],
        ["/memes#classic", t("经典系列", "Classics")],
        ["/memes#animals", t("萌宠动物", "Animals")],
        ["/memes#work", t("职场打工", "Work")],
        ["/guides", t("表情包用法", "Sticker guides")],
      ],
    ],
    [
      t("创作与账户", "Studio & account"),
      [
        ["/generate", t("做表情包", "Create a sticker")],
        ["/match", t("文章配图", "Illustrate an article")],
        ["/library", t("我的图库", "My library")],
        ["/library?tab=folders", t("我的素材夹", "My folders")],
        ["/dashboard", t("控制台", "Dashboard")],
        ["/pricing", paymentsEnabled ? t("套餐与价格", "Plans") : t("免费权益", "Free benefits")],
      ],
    ],
    [
      t("关于", "About"),
      [
        ["/about", t("产品介绍", "About Moodisle")],
        ["/licensing", t("素材授权", "Image licenses")],
        ["/dmca", t("版权与下架", "Takedowns")],
        ["/terms", t("服务说明", "Terms")],
        ["/privacy", t("隐私与数据", "Privacy")],
        ["/refund", t("付款与退款", "Refunds")],
        ["/contact", t("联系我们", "Contact")],
      ],
    ],
  ];
  return `<div class="foot structured-foot"><div>${brand()}<p class="foot-description">${t("找表情、做表情，把合适的图放进文章。","Find reactions, create stickers and illustrate your articles.")}</p></div>${cols.map(([name, links]) => `<nav aria-label="${e(name)}"><h3>${e(name)}</h3>${links.map(([p, l]) => `<a data-nav href="${e(href(p))}">${e(l)}</a>`).join("")}</nav>`).join("")}</div><div class="foot foot-credit">© ${new Date().getFullYear()} 梗屿 Moodisle</div>`;
}
export function searchAlternatives(rows, params, { t, e, href }) {
  if (!rows?.length) return "";
  const next = new URLSearchParams(params);
  for (const key of ["offset", "request", "limit", "preview"]) next.delete(key);
  const links = rows.map(({query, total}) => {
    next.set("q", query);
    const count = t(`${total} 张`, `${total} ${total === 1 ? "image" : "images"}`);
    return `<a class="chip" data-nav href="${e(href("/search?" + next))}"><span>${e(query)}</span><small>${e(count)}</small></a>`;
  });
  const label = t("试试这些相关词", "Try related searches");
  return `<nav class="search-alternatives" aria-label="${e(label)}"><strong>${e(label)}</strong><div class="chips">${links.join("")}</div></nav>`;
}
export function initQuickSearch(d, { t, e, api, navigate, lang, items, href, loadCatalog }) {
  const source = d.querySelector("input[name=q]"),
    content = d.querySelector("[data-results]"),
    target = d.querySelector("[data-quick-controls]");
  let format = "",
    group = "",
    safe = false,
    timer,
    version = 0;
  const formats = [
    ["", "全部", "All"],
    ["meme", "表情包", "Memes"],
    ["gif", "动图", "GIFs"],
    ["emoji", "Emoji", "Emoji"],
    ["photo", "照片", "Photos"],
    ["artwork", "艺术作品", "Artwork"],
  ];
  const categories = [
    ["", "全部话题", "All topics"],
    ["work", "上班日常", "At work"],
    ["mood", "情绪反应", "Feelings"],
    ["chat", "聊天必备", "Chat"],
    ["life", "日常生活", "Everyday"],
  ];
  function params() {
    const p = new URLSearchParams(),
      q = source.value.trim();
    if (q) p.set("q", q);
    if (format) p.set("kind", format);
    if (group) p.set("category", group);
    if (safe) {
      p.set("commercial", "1");
      p.set("no_credit", "1");
    }
    return p;
  }
  function controls() {
    target.innerHTML = `<div class="chips">${formats.map(([k, z, n]) => `<button type="button" class="chip ${k === format ? "active" : ""}" aria-pressed="${format === k}" data-format="${k}">${t(z, n)}</button>`).join("")}</div><label class="safe-filter"><input type="checkbox" ${safe ? "checked" : ""} data-safe> ${t("可商用且免署名", "Commercial use, no attribution required")}</label><div class="quick-categories">${categories.map(([k, z, n]) => `<button class="${group === k ? "on" : ""}" aria-pressed="${group === k}" data-group="${k}">${t(z, n)}</button>`).join("")}</div>`;
  }
  const landing = () =>
    `<p class="quick-sub">${t("试试这样搜", "Try a phrase")}</p><div class="chips">${[
      t("终于下班了","finally home"), t("开会时的我","another meeting"), t("谢谢你","thank you")
    ].map(text => `<button type="button" class="chip" data-phrase="${e(text)}">${e(text)}</button>`).join("")}</div>
    <p class="quick-sub">${t("热门标签", "Popular tags")}</p><div class="chips">${topTags(items,lang,12).map(tag =>
      `<a data-nav class="chip" href="${e(href("/tag/" + encodeURIComponent(tag)))}">${e(tag)}</a>`).join("")}</div>
    <p class="quick-keys"><kbd>Enter</kbd> ${t("查看全部结果", "See all results")} <kbd>Esc</kbd> ${t("关闭", "Close")}</p>`;
  function resultCard(item) {
    const detail = href("/meme/" + encodeURIComponent(item.id));
    const title = lang === "en" ? item.title_en || item.title : item.title;
    if (gifPosterPath(item))
      return `<div>${galleryTile(item, detail, title, e, t)}<a data-nav href="${e(detail)}"><span>${e(title)}</span></a></div>`;
    return `<a data-nav href="${e(detail)}"><img src="${e(siteUrl(item.src))}" alt=""><span>${e(title)}</span></a>`;
  }
  async function refresh() {
    const token = ++version,
      p = params();
    clearTimeout(timer);
    if (!p.size) {
      content.innerHTML = landing();
      return;
    }
    content.textContent = t("正在查找…", "Searching…");
    timer = setTimeout(async () => {
      try {
        let qs = new URLSearchParams(p);
        qs.set("limit", "8");
        qs.set("preview", "1");
        const result = await api("/api/v1/search?" + qs);
        if (token !== version || !d.open) return;
        const matches = result.total
          ? `<div class="quick-grid">${result.items.map(resultCard).join("")}</div>`
          : searchAlternatives(result.suggestions, p, { t, e, href });
        content.innerHTML = `<p class="quick-sub">${result.total} ${t("个匹配", "matches")}</p>${matches}<a class="btn light" data-nav href="${e(href("/search?" + p))}">${t("打开搜索结果", "View results")}</a>`;
      } catch (err) {
        if (token === version) content.textContent = err.message;
      }
    }, 150);
  }
  d.addEventListener("click", (ev) => {
    const el = ev.target.closest("button");
    if (!el) return;
    if (el.hasAttribute("data-phrase")) { source.value = el.dataset.phrase; source.focus(); refresh(); return; }
    const isFormat = el.hasAttribute("data-format");
    if (isFormat) format = el.dataset.format;
    else if (el.hasAttribute("data-group")) group = el.dataset.group;
    else return;
    for (const peer of el.parentElement.querySelectorAll("button")) {
      peer.setAttribute("aria-pressed", String(peer === el));
      peer.classList.toggle(isFormat ? "active" : "on", peer === el);
    }
    refresh();
  });
  d.addEventListener("change", (ev) => {
    if (ev.target.matches("[data-safe]")) {
      safe = ev.target.checked;
      refresh();
    }
  });
  source.addEventListener("input", refresh);
  d.addEventListener(
    "close",
    () => {
      clearTimeout(timer);
      version++;
    },
    { once: true },
  );
  d.querySelector("form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    navigate("/search?" + params());
  });
  controls();
  content.innerHTML = landing();
  if (!items.length) loadCatalog().then(rows => {
    items = rows;
    if (d.open && !params().size) content.innerHTML = landing();
  });
}
