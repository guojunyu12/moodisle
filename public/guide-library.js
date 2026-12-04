import { siteUrl } from "./site-url.js";
const guideRequests = new Map();
function readGuides(file) {
  if (!guideRequests.has(file)) {
    const request = fetch(siteUrl("/" + file))
      .then((response) => {
        if (!response.ok) throw new Error("Guide library unavailable");
        return response.json();
      })
      .catch((error) => {
        guideRequests.delete(file);
        throw error;
      });
    guideRequests.set(file, request);
  }
  return guideRequests.get(file);
}
function cleanSlug(value) {
  try {
    return decodeURIComponent(value || "");
  } catch {
    return value || "";
  }
}
function suggested(guide, items) {
  const candidates = items.filter(
    (row) =>
      (!guide.kind || row.kind === guide.kind) &&
      (!guide.commercial || row.commercial_use || row.commercial),
  );
  const scored = candidates
    .map((row, index) => {
      const tags = new Set([...(row.tags || []), ...(row.tags_en || [])]);
      const title = (row.title || "").toLowerCase();
      let score = guide.featured === row.id ? 100 : 0;
      for (const [i, term] of guide.terms.entries()) {
        const weight = guide.terms.length - i;
        if (tags.has(term)) score += 5 + weight;
        if (title.includes(term.toLowerCase())) score += 9 + weight;
      }
      return { row, index, score };
    })
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score || a.index - b.index);
  const pool = scored.map((x) => x.row);
  const chosen = pool.slice(0, 1),
    seen = new Set(chosen.map((x) => x.source_collection || "original"));
  for (const x of pool) {
    const collection = x.source_collection || "original";
    if (!seen.has(collection)) {
      chosen.push(x);
      seen.add(collection);
    }
  }
  return {
    count: pool.length,
    images: [...chosen, ...pool.filter((x) => !chosen.includes(x))].slice(0, 12),
  };
}
function guideHref(g) {
  return "/guides/" + encodeURIComponent(g.slug);
}
const groupSteps = {
  scene: [
    [
      "先写下当下要说的那句话，确定是邀请、回应还是收尾。",
      "Write what you need to say. Is it an invitation, a reaction or a sign-off?",
    ],
    [
      "预览角色的动作或神情，看它和你的语气是否一致。",
      "Preview the pose or expression and check that it matches the tone of your words.",
    ],
  ],
  people: [
    [
      "先回想对方平时怎样跟你聊天，确定措辞和称呼。",
      "Think about how the recipient usually talks with you and choose your opening words.",
    ],
    [
      "把具体想说的话写在图外，即使对方暂时看不到图也能理解。",
      "Put the actual message outside the image, so it makes sense even if the picture has not loaded.",
    ],
  ],
  platform: [
    [
      "打开下方素材页，先在接近手机缩略图的大小看一遍。",
      "Open an example and check it at about the size it will appear on a phone.",
    ],
    [
      "把图片放进目标聊天框或草稿预览，再核对文字的位置和动效。",
      "Place the image in a draft or chat preview and check text placement and motion.",
    ],
  ],
  howto: [
    [
      "从示例中打开一张图，查看格式、尺寸和可用操作。",
      "Open one of the examples and inspect its format, dimensions and available actions.",
    ],
    [
      "先在草稿中完成一次操作，预览无误后再保存或使用。",
      "Try the operation in a draft and preview the result before saving or sharing it.",
    ],
  ],
  selection: [
    [
      "对照下方实图，看人物姿态、视线或构图最先传达什么。",
      "Compare the examples and note what the pose, gaze or framing communicates first.",
    ],
    [
      "把候选图缩小到实际发布尺寸，留下重点仍然清楚的那张。",
      "Reduce your choices to their final display size and select the image whose subject remains clear.",
    ],
  ],
};
function actionPath(g, lang) {
  if (g.browse) return g.browse;
  const query = new URLSearchParams({
    q: lang === "en" ? g.search_en : g.terms[0],
  });
  if (g.kind) query.set("kind", g.kind);
  return "/search?" + query;
}
function guideViewTools(ctx) {
  const { lang, e, href, t } = ctx;
  const l = (p) => p?.[lang === "en" ? 1 : 0] || p?.[0] || "";
  const link = (path, label, cls = "") =>
    `<a data-nav class="${e(cls)}" href="${e(href(path))}">${e(label)}</a>`;
  const itemTitle = (row) =>
    lang === "en" ? row.title_en || row.title : row.title;
  const formats = {
    gif: ["GIF 动图", "Animated GIF"],
    artwork: ["艺术作品", "Art"],
    photo: ["照片", "Photo"],
    emoji: ["Emoji 插画", "Emoji illustration"],
    meme: ["静态表情", "Still sticker"],
  };
  const format = (row) => l(formats[row.kind] || [row.kind, row.kind]);
  const detailPath = (row) => "/meme/" + encodeURIComponent(row.id);
  return { l, link, itemTitle, format, detailPath };
}
async function loadSourceGuide(lang, slug) {
  const params = new URLSearchParams({ lang, slug, promote: "0" });
  const response = await fetch(siteUrl("/api/web/guides?" + params), {cache: "no-store"});
  if (!response.ok) throw new Error("Guide unavailable");
  return (await response.json()).guide;
}
function primaryGuideView(ctx, guides, guide) {
  const {view, e, t} = ctx;
  const {l, link} = guideViewTools(ctx);
  const title = t("使用指南", "User guides");
  const home = link("/", t("首页", "Home"));
  if (!guide) {
    view.innerHTML = `<nav class="crumb">${home} / ${e(title)}</nav><header class="pagehead guide-library-head"><h1>${e(title)}</h1></header>
      <nav class="guidegroup" aria-label="${e(title)}"><div>${guides.map(g => link(guideHref(g), l(g.title), "guidecard")).join("")}</div></nav>`;
    return title;
  }
  const name = l(guide.title);
  view.innerHTML = `<nav class="crumb">${home} / ${link("/guides", title)}</nav>
    <header class="pagehead help-intro"><h1>${e(name)}</h1><p>${e(l(guide.advice))}</p></header>
    <section class="guide-steps"><h2>${e(t("使用步骤", "Steps"))}</h2><ol>${guide.steps.map(step => `<li>${e(l(step))}</li>`).join("")}</ol>
    ${link(guide.action, l(guide.action_label), "btn dark")}</section>`;
  return name;
}
function articleView(ctx, g) {
  const { view, e, t, items, grid } = ctx,
    { l, link, itemTitle, format, detailPath } = guideViewTools(ctx);
  const selected = suggested(g, items),
    row = selected.images[0],
    name = l(g.title);
  const demo = actionPath(g, ctx.lang);
  const actionLabel =
    demo === "/match"
      ? t("打开文章配图", "Illustrate an article")
      : demo === "/generate"
        ? t("打开制作器", "Open the maker")
        : t("在图库里继续找", "Search the library");
  const articleHeader = `<nav class="crumb" aria-label="${e(t("面包屑导航", "Breadcrumb"))}">${link("/", t("首页", "Home"))} / ${link("/guides", t("表情包用法", "Guides"))}</nav><header class="pagehead help-intro"><h1>${e(name)}</h1><p>${e(l(g.advice))}</p></header>`;
  const caption = `<section class="guide-example"><div><h2>${e(t("可以这样说", "An example in context"))}</h2><blockquote>${e(l(g.caption))}</blockquote></div>${row ? `<a data-nav href="${e(ctx.href(detailPath(row)))}"><img src="${e(siteUrl(row.src))}" alt="${e(itemTitle(row))}"><span>${e(itemTitle(row))}</span></a>` : ""}</section>`;
  const second = selected.images[1];
  const specific =
    g.group === "selection" && second
      ? t(
          `对比「${itemTitle(row)}」和「${itemTitle(second)}」，挑出最适合上面那句配文的一张。`,
          `Compare “${itemTitle(row)}” with “${itemTitle(second)}” and decide which best fits the sample caption.`,
        )
      : row
        ? t(
            `打开「${itemTitle(row)}」，看一眼${format(row)}在当前场景中的效果。`,
            `Preview “${itemTitle(row)}” to see how this ${format(row).toLowerCase()} works in context.`,
          )
        : l(g.advice);
  const steps = [
    l(groupSteps[g.group][0]),
    specific,
    l(groupSteps[g.group][1]),
  ];
  const guideSteps = `<section class="guide-steps"><h2>${e(t("使用步骤", "Try it step by step"))}</h2><ol>${steps.map((s) => `<li>${e(s)}</li>`).join("")}</ol>${link(demo, actionLabel, "btn dark")}</section>`;
  const imageShelf = row
    ? `<section class="guidegroup guide-images" aria-label="${e(t("适合这个场景的图", "Images for this guide"))}">${grid(selected.images)}</section>`
    : "";
  const sourceText = row
    ? `${t("首图", "The example")} ${t("「", "“")}${e(itemTitle(row))}${t("」", "”")} · ${e(format(row))} · ${e(row.width)} × ${e(row.height)} · ${e(row.license)}. ${e(row.attribution_required ? t("公开发布时请保留素材页列出的署名和许可。", "Keep the listed attribution and license when publishing.") : t("详情页提供这张图的授权说明。", "Its detail page carries the applicable usage terms."))} ${row.credit ? e(row.credit) + " " : ""}${link(detailPath(row), t("查看这张图", "View image details"))}`
    : "";
  const commonQuestion =
    row?.kind === "gif"
      ? [
          t("怎样在聊天中保留动画？", "How can I preserve the animation?"),
          e(
            t(
              "在详情页下载原始 GIF，发送前预览一次完整循环。",
              "Download the original GIF from the detail page and preview a full loop before sending.",
            ),
          ),
        ]
      : [
          t("如何留到下次再用？", "How can I find my choice again?"),
          e(
            t(
              "在卡片或详情页面使用收藏，登录后在「我的图库」的「收藏」里可以再次找到它。",
              "Save the image from its card or detail page. When signed in, open Favorites in My library.",
            ),
          ),
        ];
  const faqPairs = [commonQuestion];
  if (row)
    faqPairs.push([
      t(
        "这张示例图是什么格式，使用时需要保留什么？",
        "What format and credit apply to the example?",
      ),
      sourceText,
    ]);
  const faq = `<section class="guide-faq"><h2>${e(t("常见问题", "Frequently asked questions"))}</h2>${faqPairs.map(([q, v]) => `<details><summary>${e(q)}</summary><p>${v}</p></details>`).join("")}</section>`;
  view.innerHTML = articleHeader + imageShelf + caption + guideSteps + faq;
  view.querySelectorAll(".guide-images .mcard").forEach((card,index) => {
    const item = selected.images[index];
    const scene = (ctx.lang === "en" ? item.scene_en : item.scene) || (ctx.lang === "en" ? item.alt_en : item.alt);
    if (scene) card.insertAdjacentHTML("beforeend", `<p class="guide-card-scene">${e(scene)}</p>`);
  });
  return name;
}
function sourceArticle(ctx, guide, localGuide) {
  const {e,t,view,href} = ctx, {link,l} = guideViewTools(ctx);
  const title = guide.title || guide.slug;
  const languageSwitch = document.querySelector("[data-lang]");
  if (languageSwitch && guide.alternate_path) languageSwitch.href = siteUrl(guide.alternate_path);
  const images = (guide.images || []).filter(row => row.src);
  const local = localGuide ? link(guideHref(localGuide), l(localGuide.title), "guidecard") : "";
  const cards = images.map(row => `<article class="mcard"><a data-nav href="${e(href("/meme/"+encodeURIComponent(row.local_id)))}"><img loading="lazy" src="${e(siteUrl(row.src))}" alt="${e(row.title)}"><strong>${e(row.title)}</strong></a></article>`).join("");
  view.innerHTML = `<nav class="crumb">${link("/", t("首页", "Home"))} / ${link("/guides", t("使用指南", "User guides"))}</nav>
    <header class="pagehead help-intro"><h1>${e(title)}</h1><a class="btn light" href="${e(guide.source_url)}" rel="noopener noreferrer" target="_blank">${e(t("阅读原站指南 ↗","Read the source guide ↗"))}</a></header>
    ${images.length ? `<section class="guidegroup guide-images"><h2>${e(t("指南配图", "Guide illustrations"))}</h2><div class="card-grid">${cards}</div></section>` : ""}
    ${local ? `<section class="guidegroup"><h2>${e(t("本站相关指南", "Related studio guide"))}</h2>${local}</section>` : ""}`;
  return title;
}
async function renderGuideLibrary(ctx) {
  const { e, t, view, parts } = ctx;
  const { link } = guideViewTools(ctx);
  const list = await readGuides("guide-library.json");
  const slug = cleanSlug(parts[1]);
  view.classList.add("disc-surface", slug ? "disc-guide" : "disc-guides");
  const main = list.find(guide => guide.slug === slug);
  if (!slug || main) return primaryGuideView(ctx, list, main);
  const archive = await readGuides("guide-archive.json");
  const legacy = archive.find(guide => guide.slug === slug || guide.aliases.includes(slug));
  if (legacy?.slug === slug) return articleView(ctx, legacy);
  const source = await loadSourceGuide(ctx.lang, slug).catch(() => null);
  if (source) return sourceArticle(ctx, source, legacy);
  if (legacy) return articleView(ctx, legacy);
  view.innerHTML = `<div class="blank"><h1>${e(t("找不到这篇指南", "Guide not found"))}</h1>${link("/guides", t("浏览全部指南", "Browse all guides"), "btn dark")}</div>`;
  return t("指南", "Guides");
}

export { renderGuideLibrary };
