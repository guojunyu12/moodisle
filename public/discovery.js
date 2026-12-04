import { galleryTile, gifPosterPath } from "./gif-preview.js";
import { siteUrl } from "./site-url.js";
import { searchAlternatives } from "./shell.js";
import { readShowcase, showExamplePairs } from "./demo-showcase.js";
import {
  animal,
  directoryAnchors,
  directoryThemes,
  referenceCollections,
} from "./reference-collections.js";

const cats = {
  work: ["职场打工", "At work"],
  mood: ["情绪反应", "Feelings"],
  chat: ["日常聊天", "Conversation"],
  life: ["生活日常", "Everyday life"],
};
const formats = {
  meme: ["静态表情", "Stickers"],
  gif: ["GIF 动图", "GIFs"],
  emoji: ["Emoji", "Emoji"],
  artwork: ["艺术作品", "Art"],
  photo: ["实拍照片", "Photos"],
};
const themes = [
  ["animals", "萌宠动物", "Animals", animal],
  [
    "school",
    "学习校园",
    "School & study",
    /学生|开学|考试|上课|写作业|学习|毕业|早八|\b(school|student|study|exam|class|education)\b/i,
  ],
  [
    "greetings",
    "日常问候",
    "Greetings",
    /早安|晚安|收到|问好|招呼|谢谢|感谢|生日|午安|明白|\b(hello|morning|night|thanks|greeting|roger|noted)\b/i,
  ],
  [
    "love",
    "喜欢与陪伴",
    "Love & friendship",
    /想你|爱你|比心|爱心|陪伴|拥抱|亲亲|好朋友|送花|\b(love|hug|affection|heart|friendship)\b/i,
  ],
  [
    "food",
    "吃喝玩乐",
    "Food & fun",
    /美食|吃饭|咖啡|旅行|玩耍|跳舞|唱歌|开饭|运动|零食|派对|\b(food|coffee|dance|party|travel|snack|dinner|music)\b/i,
  ],
  [
    "holidays",
    "节日庆祝",
    "Celebrations",
    /新年|放假|庆祝|生日|过节|春节|圣诞|周末|\b(festival|holiday|celebrate|birthday|christmas|weekend)\b/i,
  ],
  [
    "tech",
    "科技与生活",
    "Technology",
    /程序员|编程|代码|工具|电脑|机器人|键盘|科技|\b(tech|computer|programming|robot|keyboard)\b/i,
  ],
];
function verifiedMatch(item) {
  return ["identical-bytes", "identical-pixels"].includes(item.reference_match);
}
function verifiedCount(items) {
  return items.filter(verifiedMatch).length;
}
function characterTopics(groups) {
  return groups.filter(g => g.scope.character && g.rows.length).map(g => ({
    tag: g.label, cover: g.rows[0], count: g.rows.length, path: g.path,
  }));
}
function firstTopics(rows, limit) {
  const seen = new Set();
  return rows.filter(row => {
    const key = row.tag.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, limit);
}
function balanced(rows, limit) {
  const groups = Object.keys(formats).map((key) => {
    const group = rows.filter((row) => row.kind === key),
      local = [],
      added = [];
    group.forEach((row) =>
      (row.memecub_url || row.src.includes("/imported/") ? added : local).push(
        row,
      ),
    );
    const sorted = [];
    for (let i = 0; i < Math.max(local.length, added.length); i++) {
      if (local[i]) sorted.push(local[i]);
      if (added[i]) sorted.push(added[i]);
    }
    return sorted;
  });
  const out = [];
  for (let i = 0; out.length < limit && groups.some((g) => g[i]); i++) {
    for (const g of groups) {
      if (g[i]) out.push(g[i]);
      if (out.length === limit) break;
    }
  }
  return out;
}
function helpers(ctx) {
  const { t, e, href, lang, items, icon } = ctx;
  const title = (x) => (lang === "en" ? x.title_en : "") || x.title;
  const tags = (x) =>
    lang === "en" && x.tags_en?.length ? x.tags_en : x.tags || [];
  const image = (x) =>
    `<img loading="lazy" src="${e(siteUrl(gifPosterPath(x) || x.src))}" alt="${e(title(x))}">`;
  const link = (path, text, cls = "") =>
    `<a data-nav class="${e(cls)}" href="${e(href(path))}">${text}</a>`;
  const chip = (path, label) => link(path, e(label), "chip");
  const perTag = (title) => "/tag/" + encodeURIComponent(title),
    perItem = (x) => "/meme/" + encodeURIComponent(x.id);
  const pills = (links) =>
    `<div class="chips discover-pills">${links.join("")}</div>`;
  const heading = (label, more, url) =>
    `<div class="section-head"><h2>${e(label)}</h2>${url ? link(url, e(more) + icon("chevron"), "all") : ""}</div>`;
  const section = (label, body, more = "", url = "", id = "") =>
    `<section class="discover-section"${id ? ` id="${e(id)}"` : ""}>${heading(label, more, url)}${body}</section>`;
  const empty = (msg) => `<div class="discover-empty">${e(msg)}</div>`;
  const faq = (rows) =>
    `<div class="discover-faq">${rows.map(([q, a]) => `<details><summary>${e(q)}<span aria-hidden="true">+</span></summary><p>${a}</p></details>`).join("")}</div>`;
  const crumbs = (label, group = "") =>
    `<nav class="crumb" aria-label="${t("导航路径", "Breadcrumb")}">${link("/", t("首页", "Home"))}${icon("chevron")}${link("/memes", t("表情包图库", "Library"))}${group ? icon("chevron") + group : ""}${icon("chevron")}<span>${e(label)}</span></nav>`;
  function topics(rows) {
    const map = new Map();
    for (const row of rows) {
      for (const raw of new Set(tags(row))) {
        const tag = String(raw).trim(),
          k = tag.toLowerCase();
        if (!tag || tag.length > 48) continue;
        if (!map.has(k)) map.set(k, { tag, cover: row, count: 0 });
        map.get(k).count++;
      }
    }
    return [...map.values()].sort((a, b) => b.count - a.count);
  }
  function diverse(rows, limit) {
    const all = topics(rows),
      seen = new Set(),
      picked = [];
    for (const row of all) {
      if (seen.has(row.cover.id)) continue;
      seen.add(row.cover.id);
      picked.push(row);
      if (picked.length === limit) return picked;
    }
    return [...picked, ...all.filter((x) => !picked.includes(x))].slice(
      0,
      limit,
    );
  }
  const cards = (rows) =>
    `<div class="discover-topic-grid">${rows.map((x) => link(x.path || perTag(x.tag), `${image(x.cover)}<span><strong>${e(x.tag)}</strong><small>${x.count} ${t("张", "images")}</small></span>`, "discover-topic")).join("")}</div>`;
  function collections() {
    const groups = [];
    function add(id, label, rows, path, scope = {}) {
      groups.push({ id, label, rows, path, scope });
    }
    for (const [id, zh, en, match, section] of [
      ...referenceCollections,
      ...directoryThemes,
    ]) {
      if (section === "character") {
        const members = items.filter(match);
        if (members.length) add(id, t(zh, en), members, "/c/" + id, {theme: id, character: true});
        continue;
      }
      const originals = items.filter(
        (item) =>
          item.reference_positions?.[id] ||
          item.reference_collection === id ||
          item.demo_collections?.includes(id),
      );
      add(
        id,
        t(zh, en),
        originals.length ? originals : items.filter(match),
        "/c/" + id,
        { theme: id },
      );
    }
    for (const [id, names] of Object.entries(cats))
      add(
        id,
        t(...names),
        items.filter((x) => x.category === id),
        "/c/" + id,
        { category: id },
      );
    for (const [id, names] of Object.entries(formats))
      add(
        id,
        t(...names),
        items.filter((x) => x.kind === id),
        "/search?kind=" + id,
        { kind: id },
      );
    for (const [id, z, n, pattern] of themes)
      add(
        id,
        t(z, n),
        items.filter(
          typeof pattern === "function"
            ? pattern
            : (x) =>
                pattern.test(
                  [
                    x.title,
                    x.title_en,
                    ...(x.tags || []),
                    ...(x.tags_en || []),
                  ].join(" "),
                ),
        ),
        "/c/" + id,
        { theme: id },
      );
    return groups;
  }
  function remix(rows, gallery) {
    if (gallery?.length) {
      return `<section class="discover-remix"><div><h2>${t("一句话做同款表情", "Remix a character")}</h2><p>${t("换一组角色，看看参考图和生成结果，再将角色带入制作器。", "Choose a character, compare the reference and result, and open it in the studio.")}</p></div><div class="wb-panel" data-home-examples></div></section>`;
    }
    const picks = rows
      .filter((v) => v.kind === "meme" || v.kind === "emoji")
      .slice(0, 3);
    return `<section class="discover-remix"><div><h2>${t("给角色换句台词", "Give a character a new line")}</h2><p>${t("挑一张参考图，更换配文和风格，把成图存进私人图库。", "Choose a reference, change its caption and style, then save it to your library.")}</p>${link("/generate", t("制作表情", "Make a sticker"), "btn dark")}</div><div class="discover-samples">${picks.map((v) => link("/generate?ref=" + encodeURIComponent(v.id), image(v) + `<span>${e(title(v))}</span>`, "discover-sample")).join("")}</div></section>`;
  }
  function article() {
    const x = items.find((v) => v.id === "clockout-cat") || items[0];
    return `<section class="discover-article"><div><h2>${t("把表情配进文章", "Add reactions to your writing")}</h2><p>${t("粘贴文章，按段落匹配图库素材，再复制带图 Markdown。", "Paste a draft, match images to paragraphs, and copy the illustrated Markdown.")}</p>${link("/match", t("打开文章配图", "Illustrate an article"), "btn dark")}</div>${x ? `<div class="discover-draft"><div><small>${t("配图示例", "Article example")}</small><p>${t("忙了一整周，终于等到下班。", "A long week, and finally it’s time to clock out.")}</p></div>${link(perItem(x), image(x))}</div>` : ""}</section>`;
  }
  const commonFAQ = () =>
    faq([
      [
        t("怎么把表情发到聊天里？", "How do I use a sticker in chat?"),
        t(
          "从单图详情复制图片或下载文件。发送动图时下载原始 GIF，可保留每一帧。",
          "Copy or download an image from its detail page. Download the GIF to keep its animation.",
        ),
      ],
      [
        t("能换成自己的配文吗？", "Can I use my own caption?"),
        t(
          "从详情打开「做同款」，便会把这张图带入制作器。也可以上传参考图。",
          "Use Remix on the image detail page or upload a reference to the studio.",
        ),
      ],
      [
        t("哪些图片可以商用？", "Which images can I use commercially?"),
        t(
          "每张图片有独立的许可。打开详情查看来源和授权，文章配图时可以勾选只用可商用素材。",
          "Check each image’s license and source. The article tool has a commercial-only filter.",
        ) +
          " " +
          link("/licensing", t("授权说明", "Licensing")),
      ],
      [
        t("文章如何自动配表情？", "How do I illustrate a draft?"),
        t(
          "提供正文和配图数量后，可以预览并复制插入好图片的 Markdown。",
          "Paste your draft and choose an image count, then preview and copy the finished Markdown.",
        ) +
          " " +
          link("/match", t("去配图", "Open Illustrate")),
      ],
      [
        t("搜不到合适的表情怎么办？", "What if I cannot find a match?"),
        t(
          "换个更短的动作、角色或心情词，也可以动手制作适合这次聊天的表情。",
          "Try a shorter mood, character or action. You can also make a new sticker for your conversation.",
        ) +
          " " +
          link("/generate", t("打开制作器", "Open the studio")),
      ],
    ]);
  function rank(rows, start = 1) {
    const byTag = new Map();
    for (const row of items)
      for (const k of [...(row.tags || []), ...(row.tags_en || [])]) {
        if (!byTag.has(k.toLowerCase())) byTag.set(k.toLowerCase(), row);
      }
    return `<ol class="discover-ranking" start="${start}">${rows
      .map((r, i) => {
        const ref = byTag.get(r.tag.toLowerCase());
        const delta = Number(r.rank_change) || 0;
        const badge = r.new_entry
          ? t("新上榜", "New")
          : delta
            ? (delta > 0 ? "↑" : "↓") + Math.abs(delta)
            : "";
        return `<li>${link(perTag(r.tag), `<b>${start + i}</b>${ref ? image(ref) : ""}<span><strong>${e(r.tag)}</strong><small>${e(r.count)} ${t("热度", "score")}</small></span>${badge ? `<em>${e(badge)}</em>` : ""}`)}</li>`;
      })
      .join("")}</ol>`;
  }
  return {
    title,
    tags,
    image,
    link,
    chip,
    perTag,
    perItem,
    pills,
    heading,
    section,
    empty,
    faq,
    crumbs,
    topics,
    diverse,
    cards,
    collections,
    remix,
    article,
    commonFAQ,
    rank,
  };
}
function scrollHash(view) {
  const current = location.hash;
  const target = [...view.querySelectorAll("[id]")].find(
    (v) => "#" + v.id === current,
  );
  if (target)
    requestAnimationFrame(() => target.scrollIntoView({ block: "start" }));
}
async function home(ctx, h) {
  const { view, t, e, api, formSearch, grid } = ctx;
  const hero = `<section class="discover-hero"><div><h1>${t("斗图，也要", "Say it with ")}<em>${t("有表情。", "a reaction.")}</em></h1><p>${t("搜表情、找动图，给下一条消息挑一张合适的图。", "Find expressive stickers and GIFs for your next conversation.")}</p><div class="hero-routes">${h.link("/match", t("给文章自动配图", "Illustrate an article"))}${h.link("/generate", t("一句话做同款表情", "Make a sticker from a prompt"))}</div>${formSearch()}<div class="discover-hotline" data-home-topics></div></div><div class="discover-collage" data-home-pictures></div></section>`;
  view.innerHTML = hero;
  const [summary, top, showcase] = await Promise.all([
    api("/home-index.json"), api("/api/v1/trending").catch(() => ({})), readShowcase(ctx.lang), ctx.initialSession,
  ]);
  if (!view.isConnected) return "Moodisle";
  const items = summary.items;
  h = helpers({ ...ctx, items });
  const ranked = top.tags || [],
    used = top.items || [];
  const collections = h.collections();
  const characters = collections.filter(g => g.scope.character && g.rows.length).map(g => ({
    tag: g.label, cover: g.rows[0], count: summary.collection_counts[g.rows[0].source_collection], path: g.path,
  }));
  const byId = new Map(items.map(row => [row.id, row]));
  const topics = summary.topics[ctx.lang].map(({tag, count, id}) => ({tag, count, cover: byId.get(id)}));
  const allTopics = firstTopics([...characters, ...topics], 12);
  const picks = [
    "clockout-cat",
    "roger-pigeon",
    "coffee-rescue",
    "brain-loading",
  ]
    .map((id) => items.find((v) => v.id === id))
    .filter(Boolean);
  for (const row of balanced(items, 20)) {
    if (picks.length >= 6) break;
    if (!picks.includes(row)) picks.push(row);
  }
  const heroPictures = showcase?.home?.length
    ? showcase.home
        .map((art) => `<div class="discover-print">${h.image(art)}</div>`)
        .join("")
    : picks
        .map((art) => h.link(h.perItem(art), h.image(art), "discover-print"))
        .join("");
  view.querySelector("[data-home-topics]").innerHTML = `<span>${t("推荐话题", "Explore topics")}</span>` +
    allTopics.slice(0, 10).map(v => h.chip(v.path || h.perTag(v.tag), v.tag)).join("") +
    h.chip("/trending", t("热梗榜 →", "Trending →"));
  view.querySelector("[data-home-pictures]").innerHTML = heroPictures;
  const groups = collections.filter((g) => cats[g.id] && g.rows.length);
  const studioInvite = ctx.user
    ? h.link("/library", t("打开私人图库", "Open my library"), "btn dark")
    : h.link(
        "/login?mode=register&next=%2Flibrary",
        t("免费注册", "Create an account"),
        "btn dark",
      );
  const invite = `<section class="discover-invite"><div><h2>${ctx.user ? t("继续创作", "Continue creating") : t("保存自己的表情包", "Build your own collection")}</h2><p>${ctx.user ? t("查看已收藏的素材和自己制作的表情。", "Find your saved images and creations.") : t("注册后收藏喜欢的图，免费套餐每月含 1,000 额度。", "Save your favorite images. The free plan includes 1,000 credits a month.")}</p></div>${studioInvite}</section>`;
  const sections =
    h.section(
      t("角色与话题", "Characters and topics"),
      `<div class="discover-home-topics">${h.cards(allTopics)}</div>`,
      t("全部话题", "All topics"),
      "/memes",
    ) +
    h.section(
      t("本周热梗", "This week’s trends"),
      ranked.length
        ? h.rank(ranked.slice(0, 12))
        : h.empty(
            t(
              "站内近七天的相关搜索将汇入这个榜单。",
              "This chart fills with searches for catalog topics over the last seven days.",
            ),
          ),
      t("查看榜单", "Full chart"),
      "/trending",
    ) +
    h.remix(items, showcase?.cases) +
    h.section(
      used.length
        ? t("大家最近在用", "In use this week")
        : t("图库精选", "Library picks"),
      grid(used.length ? used.slice(0, 8) : balanced(items, 8)),
      t("浏览全部", "Browse all"),
      "/search?sort=popular",
    ) +
    h.article() +
    h.section(
      t("按场景找表情", "Browse by occasion"),
      `<div class="discover-mini-groups">${groups.map((g) => h.link(g.path, `${h.image(g.rows[0])}<span><strong>${e(g.label)}</strong><small>${summary.category_counts[g.id]} ${t("张", "images")}</small></span>${ctx.icon("chevron")}`, "discover-mini-group")).join("")}</div>`,
      t("分类目录", "Category directory"),
      "/memes",
    ) +
    invite +
    h.section(
      t("常见问题", "Frequently asked questions"),
      h.commonFAQ(),
      t("使用指南", "Guides"),
      "/guides",
    );
  view.insertAdjacentHTML("beforeend", sections);
  const samplesPanel = view.querySelector("[data-home-examples]");
  if (samplesPanel) {
    showExamplePairs(samplesPanel, showcase.cases, {
      t,
      escape: e,
      destination: (example) =>
        ctx.href(
          "/generate?" +
            new URLSearchParams({ ref: example.ref, example: example.key }),
        ),
    });
  }
  return t("梗屿 · 表情包工作室", "Moodisle · Sticker studio");
}
async function directory(ctx, h) {
  const { view, t, e, items, api, icon, formSearch } = ctx;
  const allGroups = h.collections(),
    byId = new Map(allGroups.map((g) => [g.id, g])),
    [tr, sourceCards] = await Promise.all([
      api("/api/v1/trending"),
      api("/demo-topics.json").catch(() => []),
    ]);
  const trending = {
    id: "trending",
    label: t("近期热梗", "Trending now"),
    path: "/trending",
    rows: tr.items || [],
  };
  const featured = directoryAnchors.map((id) =>
    id === "trending" ? trending : byId.get(id),
  );
  const groups = featured.filter(Boolean);
  const verifiedTotal = ctx.catalogStats?.verified ?? verifiedCount(items);
  const verifiedLink = h.chip(
    "/search?verified=1",
    t(
      `已核验同款 · ${verifiedTotal} 张`,
      `Verified matches · ${verifiedTotal}`,
    ),
  );
  const topics = h.diverse(items, 42);
  const characters = characterTopics(allGroups);
  const hot = firstTopics([...characters, ...(tr.tags || []), ...topics], 10);
  const shortcuts = [
    [
      "/trending",
      "↗",
      t("热梗榜", "Trends"),
      t("看看本周流行什么", "This week’s chart"),
    ],
    [
      "/search?kind=gif",
      "GIF",
      t("动图 GIF", "GIFs"),
      t("会动的聊天反应", "Animated reactions"),
    ],
    [
      "/search?sort=popular",
      "♥",
      t("最多人用", "Most used"),
      t("大家常用的表情", "Popular images"),
    ],
    [
      "/search?sort=newest",
      "✦",
      t("最新收录", "Newest"),
      t("刚加入的素材", "Recent additions"),
    ],
    ["/search?kind=emoji", "☻", "Emoji", t("表情和符号", "Faces and symbols")],
    [
      "/c/classic-art",
      "▧",
      t("经典艺术", "Classic art"),
      t("开放授权画作", "Open-access works"),
    ],
  ];
  function topicSection(id, label, picks, extra = [], path = "") {
    const original = sourceCards.filter(
      (card) =>
        card.section === id && card.src?.startsWith("/assets/demo-reference/"),
    );
    if (original.length) {
      const cards = original
        .map((card) => {
          const target = new URL(card.topic_url);
          if (
            target.origin !== "https://memecub.com" ||
            !target.pathname.startsWith("/zh/tag/")
          )
            return "";
          const topic = decodeURIComponent(target.pathname.slice(8));
          const n = byTag.get(topic.toLowerCase())?.count || 0;
          return h.link(
            "/tag/" + encodeURIComponent(topic),
            `<img loading="lazy" src="${e(siteUrl(gifPosterPath(card) || card.src))}" alt="${e(card.title)}"><span><strong>${e(card.title)}</strong>${n ? `<small>${n} ${t("张", "images")}</small>` : ""}</span>`,
            "discover-topic",
          );
        })
        .join("");
      const textLinks = sourceCards
        .filter((card) => card.section === id && !card.src)
        .map((card) =>
          h.chip(
            "/tag/" +
              encodeURIComponent(
                decodeURIComponent(new URL(card.topic_url).pathname.slice(8)),
              ),
            card.title,
          ),
        );
      return `<section class="directory-category" id="${e(id)}"><header id="collection-${e(id)}"><h2>${e(label)}</h2>${path ? h.link(path, t("查看全部 →", "View all →")) : ""}</header><div class="discover-topic-grid">${cards}</div>${textLinks.length ? h.pills(textLinks) : ""}</section>`;
    }
    return `<section class="directory-category" id="${e(id)}"><header id="collection-${e(id)}"><h2>${e(label)}</h2>${path ? h.link(path, t("查看全部 →", "View all →")) : ""}</header>${picks.length ? h.cards(picks) : h.empty(t("近期还没有足够的站内活动。", "There is no recent activity yet."))}${extra.length ? h.pills(extra.map((v) => h.chip(h.perTag(v.tag), v.tag))) : ""}</section>`;
  }
  const ranked = new Map((tr.tags || []).map((r) => [r.tag.toLowerCase(), r]));
  const byTag = new Map(h.topics(items).map((v) => [v.tag.toLowerCase(), v]));
  const characterLabel = t("角色专题", "Character collections");
  const topicLabel = t("探索话题", "Explore topics");
  const nav = [
    ...(characters.length ? [["characters", characterLabel]] : []),
    ["hot", topicLabel],
    ...groups.map((g) => [g.id, g.label]),
  ];
  view.innerHTML = `<header class="directory-intro"><h1>${t("表情包大全", "Sticker directory")}</h1><p>${t("按角色、心情和使用场景，找到想要的表情包。", "Find stickers by character, mood and occasion.")}</p>${formSearch()}<div class="discover-hotline"><span>${t("推荐话题", "Explore topics")}</span>${hot.map(v => h.chip(v.path || h.perTag(v.tag), v.tag)).join("")}${verifiedLink}</div><nav class="directory-shortcuts">${shortcuts.map(([path, symbol, label, desc]) => h.link(path, `<b aria-hidden="true">${symbol}</b><span><strong>${e(label)}</strong><small>${e(desc)}</small></span>`)).join("")}</nav></header>
  <nav class="directory-sticky" aria-label="${t("分类目录", "Category index")}">${nav.map(([id, name]) => `<a href="#${e(id)}" class="chip">${e(name)}</a>`).join("")}</nav>${characters.length ? topicSection("characters", characterLabel, characters) : ""}${topicSection("hot", topicLabel, topics.slice(0, 28), topics.slice(28))}${groups
    .map((g) => {
      if (g.id === "trending")
        return topicSection(
          g.id,
          g.label,
          [...ranked.keys()]
            .map((k) => byTag.get(k))
            .filter(Boolean)
            .slice(0, 21),
          [],
          g.path,
        );
      const candidates = h.diverse(g.rows, 35);
      return topicSection(
        g.id,
        g.label,
        candidates.slice(0, 14),
        candidates.slice(14),
        g.path,
      );
    })
    .join(
      "",
    )}${h.section(t("按素材分类", "Browse collections"), h.pills(allGroups.filter((g) => !g.scope.character && !groups.some((x) => x.id === g.id)).map((g) => `<a data-nav id="collection-${e(g.id)}" class="chip" href="${e(ctx.href(g.path))}">${e(g.label)}</a>`)), t("全部素材", "All images"), "/search")}`;
  const sections = Array.from(view.querySelectorAll(".directory-category"));
  const chipNav = view.querySelector(".directory-sticky");
  const mark = (id) => {
    for (const anchor of chipNav.children) {
      if (anchor.hash === "#" + id)
        anchor.setAttribute("aria-current", "location");
      else anchor.removeAttribute("aria-current");
    }
  };
  const observer = new IntersectionObserver(
    () => {
      if (!view.isConnected) {
        observer.disconnect();
        return;
      }
      const current = sections
        .filter((section) => section.getBoundingClientRect().top <= 180)
        .at(-1);
      mark(current?.id || sections[0].id);
    },
    { rootMargin: "-160px 0px -45% 0px" },
  );
  sections.forEach((section) => observer.observe(section));
  chipNav.addEventListener("click", (event) => {
    const id = event.target.closest("a")?.hash.slice(1);
    if (id) mark(id);
  });
  mark(location.hash.slice(1) || nav[0][0]);
  scrollHash(view);
  return t("表情包图库", "Sticker library");
}

function resultControls(ctx, h, path) {
  const { params, t, e, href } = ctx;
  function choice(key, value, label, active) {
    const q = new URLSearchParams(params);
    q.delete("offset");
    if (value) q.set(key, value);
    else q.delete(key);
    const qs = q.toString();
    return `<a data-nav class="chip ${active ? "active" : ""}" ${active ? 'aria-current="true"' : ""} href="${e(href(path + (qs ? "?" + qs : "")))}">${e(label)}</a>`;
  }
  const kind = params.get("kind") || "",
    sort = params.get("sort") || "relevant";
  const formatRow = [
    ["", t("全部格式", "All formats")],
    ...Object.entries(formats).map(([k, v]) => [k, t(...v)]),
  ];
  const sortRow = [
    ["relevant", t("最相关", "Relevant")],
    ["popular", t("最热", "Popular")],
    ["newest", t("最新", "Newest")],
  ];
  const verified = params.get("verified") === "1";
  const verifiedLabel = t("已核验同款", "Verified matches");
  return `<div class="discover-controls">${h.pills(formatRow.map(([v, n]) => choice("kind", v, n, kind === v)))}<div class="discover-controls-row">${h.pills(sortRow.map(([v, n]) => choice("sort", v === "relevant" ? "" : v, n, sort === v || (v === "newest" && sort === "new"))))}${choice("verified", verified ? "" : "1", verifiedLabel, verified)}${choice("commercial", params.get("commercial") === "1" ? "" : "1", t("只看可商用", "Commercial use"), params.get("commercial") === "1")}</div></div>`;
}
function showDemoProgress(ctx, before) {
  const { view, t } = ctx;
  if (!view.isConnected || !view.parentElement) return;
  const panel = document.createElement("div");
  panel.className = "demo-progress";
  panel.hidden = true;
  const status = document.createElement("span");
  status.setAttribute("aria-live", "polite");
  const refresh = document.createElement("button");
  refresh.type = "button";
  refresh.textContent = t("刷新素材", "Refresh images");
  refresh.addEventListener("click", () => location.reload());
  panel.append(status, refresh);
  before.before(panel);

  const controller = new AbortController();
  let timer;
  const observer = new MutationObserver(() => {
    if (!view.isConnected) dispose();
  });
  const onPageHide = event => {
    if (!event.persisted) dispose();
  };
  function dispose() {
    clearTimeout(timer);
    controller.abort();
    observer.disconnect();
    window.removeEventListener("pagehide", onPageHide);
  }
  observer.observe(view.parentElement, { childList: true });
  window.addEventListener("pagehide", onPageHide);
  async function refreshCounts() {
    if (!view.isConnected) {
      dispose();
      return;
    }
    try {
      const res = await fetch(siteUrl("/demo-progress.json"), {
        cache: "no-store",
        signal: controller.signal,
      });
      if (!res.ok || !res.headers.get("content-type")?.includes("json")) {
        panel.hidden = true;
        return;
      }
      const data = await res.json();
      const amounts = [data.indexed, data.located, data.verified];
      if (
        !data.available ||
        !amounts.every((n) => Number.isSafeInteger(n) && n >= 0)
      ) {
        panel.hidden = true;
        return;
      }
      const count = new Intl.NumberFormat(
        ctx.lang === "en" ? "en-US" : "zh-CN",
      );
      const [indexed, located, verified] = amounts.map((n) => count.format(n));
      const category = data.categories?.[ctx.lang === "en" ? "en" : "zh"];
      const phases = {
        running: t("同步中", "Syncing"),
        media_only: t("原图下载中，目录已暂停", "Downloading images; indexing paused"),
        index_only: t("目录更新中，下载已暂停", "Indexing pages; downloads paused"),
        finished: t("本轮同步结束", "Sync finished"),
        paused: t("已暂停", "Paused"),
        idle: t("空闲", "Idle"),
      };
      const date = new Date(data.updated);
      const retry = Number(data.retry_at) * 1000;
      const retryTime = retry > Date.now() ? new Date(retry).toLocaleTimeString(
        ctx.lang === "en" ? "en-US" : "zh-CN", { hour: "2-digit", minute: "2-digit" }
      ) : "";
      const checkTime = timestamp => Number(timestamp) > 0 ? new Date(Number(timestamp) * 1000).toLocaleString(
        ctx.lang === "en" ? "en-US" : "zh-CN",
        { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }
      ) : "";
      const categoryCheckTime = checkTime(data.category_check_at);
      const fileCheckTime = checkTime(data.media_check_at);
      const stamp = Number.isFinite(date.getTime())
        ? date.toLocaleTimeString(ctx.lang === "en" ? "en-US" : "zh-CN", {
            hour: "2-digit",
            minute: "2-digit",
          })
        : "";
      const message = [
        phases[data.state],
        t(`已发现 ${indexed}`, `${indexed} discovered`),
        t(`已找到原图地址 ${located}`, `${located} original URLs located`),
        t(`本机已有原文件 ${verified}`, `${verified} original files saved locally`),
        category && t(`本次已核对 ${count.format(category.positions)} 个中文分类位置，${category.last_pages} 个中文分类已翻到末页`,
          `${count.format(category.positions)} English category positions checked; ${category.last_pages} English categories reached the last page`),
        data.category_http_status && t(`分类分页返回 HTTP ${data.category_http_status}`, `Category pagination returned HTTP ${data.category_http_status}`),
        categoryCheckTime && t(`下次检查分类分页 ${categoryCheckTime}`, `Next category page check ${categoryCheckTime}`),
        data.category_check_state === "probing" && t("分类分页已开始复查", "Category page check started"),
        data.unavailable > 0 && t(`原文件不可用 ${count.format(data.unavailable)}`, `${count.format(data.unavailable)} unavailable originals`),
        data.media_http_status && t(`原图服务器返回 HTTP ${data.media_http_status}`, `Image server returned HTTP ${data.media_http_status}`),
        fileCheckTime && t(`下次检查原图 ${fileCheckTime}`, `Next image check ${fileCheckTime}`),
        retryTime && t(`原站限流，${retryTime} 后重试`, `Rate limit: retry after ${retryTime}`),
        stamp && t(`${stamp} 更新`, `Updated ${stamp}`),
      ]
        .filter(Boolean)
        .join(" · ");
      if (status.textContent !== message) status.textContent = message;
      panel.hidden = false;
    } catch {
      panel.hidden = true;
    } finally {
      if (!controller.signal.aborted && view.isConnected)
        timer = setTimeout(refreshCounts, 30000);
    }
  }
  void refreshCounts();
}
function categorySlotCard(ctx, item) {
  if (!item.slot_state) return ctx.galleryCard(item);
  const {e, t, href} = ctx;
  const dimensions = item.width > 0 && item.height > 0 ? ` title="${e(item.width)} × ${e(item.height)} px" data-image-width="${e(item.width)}" data-image-height="${e(item.height)}"` : "";
  const attributes = `data-source-id="${e(item.source_slot_id)}" data-source-position="${e(item.source_position)}" data-slot-state="${e(item.slot_state)}"` + dimensions;
  if (item.slot_actions) return ctx.galleryCard(item).replace(/^<article /, `<article ${attributes} `);
  const detail = e(href("/meme/" + encodeURIComponent(item.id)));
  const status = item.slot_state === "thumbnail" ? t("缩略图已缓存，原图待同步", "Thumbnail cached · original pending")
    : item.slot_state === "pixel-preview" ? t("同像素预览，原文件待同步", "Pixel-matched preview · original file pending")
    : item.slot_state === "original" ? t("原图已缓存", "Original cached") : t("原图待同步", "Original pending");
  const tile = item.src ? galleryTile(item, href("/meme/" + encodeURIComponent(item.id)), item.title, e, t)
    : `<a data-nav class="tile" href="${detail}" aria-label="${e(item.title)}"><span>${e(status)}</span></a>`;
  return `<article class="mcard" ${attributes}>${tile}<div class="card-foot"><a data-nav class="card-title" href="${detail}">${e(item.title)}</a></div>${item.src ? `<p class="card-sub">${e(status)}</p>` : ""}</article>`;
}
async function resultView(ctx, h, type, term) {
  const { view, t, e, items, params, api, grid, galleryCard, formSearch } = ctx;
  const group =
    type === "c" ? h.collections().find((x) => x.id === term) : null;
  const label =
    type === "tag"
      ? t(term + "表情包", term + " stickers")
      : type === "c"
        ? group?.label || term
        : params.get("q")
          ? t(
              "“" + params.get("q") + "” 的搜索结果",
              "Results for “" + params.get("q") + "”",
            )
          : t("全部表情", "All images");
  const pagePath =
    type === "tag"
      ? h.perTag(term)
      : type === "c"
        ? "/c/" + encodeURIComponent(term)
        : "/search";
  const limit = type === "search" ? 36 : 48,
    initial = Math.max(0, Number(params.get("offset")) || 0);
  const savedList = ctx.beginListHistory?.(view);
  const previousCount = savedList?.count || 0;
  const emptyReference = type === "c" && ctx.catalogStats?.emptyReferenceCollections?.includes(term) &&
    params.get("verified") !== "1";
  const sourceOrder = type === "c" && !group?.scope.character && [...params].every(([key, value]) => key === "offset" || (key === "sort" && ["", "relevance"].includes(value)));
  async function load(offset, pageSize = offset > 0 && type === "c" ? 36 : limit) {
    const q = new URLSearchParams(params);
    if (sourceOrder) {
      const request = new URLSearchParams({category:term, lang:ctx.lang, offset:String(offset), limit:String(pageSize), progress:offset === initial ? "auto" : "0", source_page:"1"});
      const result = await api("/api/web/category-slots?" + request);
      if (result.page) return result.page;
    }
    if (sourceOrder && emptyReference) return { items: [], total: 0 };
    if (q.get("sort") === "newest") q.set("sort", "new");
    q.set("limit", String(pageSize));
    q.set("offset", String(offset));
    if (type === "tag") {
      q.set("tag", term);
      q.set("lang", ctx.lang);
    }
    if (type === "c" && !group?.scope.character && (ctx.catalogStats?.collections?.[term] ||
        (q.get("verified") === "1" && referenceCollections.some(([id]) => id === term)))) {
      q.set("collection", term);
      q.set("lang", ctx.lang);
      return api("/api/v1/search?" + q);
    }
    if (type === "c" && group?.scope.theme) {
      // Themes overlap categories. Intersect with the server's ordering so filters retain their meaning.
      let all = [];
      if (q.get("sort") === "popular") {
        const ranking = await api("/api/v1/trending");
        const scores = new Map(ranking.items.map((x) => [x.id, x.score]));
        all = group.rows
          .slice()
          .sort((a, b) => (scores.get(b.id) || 0) - (scores.get(a.id) || 0));
      } else if (q.get("sort") === "new") all = group.rows.slice().reverse();
      else {
        const position = (item) => {
          if (!verifiedMatch(item)) return Infinity;
          const rank = Number(
            item.reference_positions?.[term] ??
              (item.reference_collection === term
                ? item.reference_position
                : undefined),
          );
          return Number.isFinite(rank) ? rank : Infinity;
        };
        all = group.rows.slice().sort((a, b) => {
          const left = position(a),
            right = position(b);
          return left === right ? 0 : left - right;
        });
      }
      const kind = q.get("kind"),
        verified = q.get("verified") === "1",
        commercial = q.get("commercial") === "1";
      all = all.filter(
        (x) =>
          (!kind || x.kind === kind) &&
          (!commercial || x.commercial) &&
          (!verified || verifiedMatch(x)),
      );
      return { items: all.slice(offset, offset + pageSize), total: all.length };
    }
    if (type === "c")
      Object.entries(group?.scope || { category: term }).forEach(([k, v]) =>
        q.set(k, v),
      );
    return api("/api/v1/search?" + q);
  }
  // Search and tag results accept up to 250 rows per request. Source categories
  // keep their original page boundaries and may provide a non-contiguous next offset.
  const firstSize = type === "c" ? undefined : Math.min(250, Math.max(limit, previousCount));
  const batch = await load(initial, firstSize);
  let offset = batch.next_offset ?? initial + batch.items.length;
  let displayed = batch.items.length;
  let recorded = batch.total;
  let reported = batch.source_total;
  const first = batch.items[0];
  const search = type === "search";
  const searchedTerm = search && params.get("q")?.trim();
  const suggestions = search && !searchedTerm
    ? h.diverse(balanced(items, 80), 7).filter((x) => x.tag !== term)
    : [];
  const alternatives = searchedTerm && !batch.total
    ? searchAlternatives(batch.suggestions, params, ctx) : "";
  const emptyResults = batch.pending_topic
    ? h.empty(t("这个专题的原图正在同步到本机。","Original images from this topic are being saved locally.")) +
      `<button class="btn light" type="button" data-reload-topic>${t("刷新专题","Refresh topic")}</button> <a href="${e(batch.pending_topic)}" target="_blank" rel="noreferrer">${t("查看原站专题","View reference topic")} ↗</a>`
    : type === "c" && group && !group.rows.length
      ? h.empty(
          t(
            "本站尚未收录这个专题的素材。",
            "There are no images in this collection yet.",
          ),
        ) +
        h.pills([
          h.chip("/c/cartoon", t("浏览卡通角色", "Browse cartoon characters")),
          h.chip("/memes", t("浏览所有分类", "Browse all categories")),
        ])
      : alternatives
        ? `<div class="discover-empty">${e(t("没有素材同时匹配这些条件。", "No images match all of these terms and filters."))}${alternatives}</div>`
      : type === "search" && params.get("q") && !["kind","commercial","no_credit","verified","category","min_size","tag"].some(key => params.get(key))
        ? h.empty(t("图库里还没有与「" + params.get("q") + "」匹配的素材。", "The library has no matches for “" + params.get("q") + "” yet."))
        + h.pills([h.chip("/memes", t("浏览图库", "Browse the library"))])
      : h.empty(
          t(
            "这个组合还没有匹配结果，试试短词或其他格式。",
            "No images match this combination. Try another term or format.",
          ),
        );
  function cardCount(total, sourceTotal) {
    if (!batch.recorded_slots) return total + " " + t("张素材", "images");
    if (sourceTotal == null) return total + " " + t("个已记录卡位", "recorded positions");
    return t(`已记录 ${total} 个卡位，原站共 ${sourceTotal} 个`, `${total} recorded positions · ${sourceTotal} reported by the source`);
  }
  const quantity = `<small class="resultsline" data-result-count aria-live="polite">${e(cardCount(recorded, reported))}</small>`;
  function categoryCoverage(progress) {
    const positioned = (n) => `${n} ${n === 1 ? "position" : "positions"}`;
    const inventory = t(`已定位原图 ${progress.originals_located} 个卡位，已缓存 ${progress.originals_cached} 个卡位（${progress.unique_files} 个文件）。`,
      `Originals located for ${positioned(progress.originals_located)}. Cached at ${positioned(progress.originals_cached)} (${progress.unique_files} ${progress.unique_files === 1 ? "file" : "files"}).`);
    const boundary = progress.terminal_basis === "source-total" ? t("已达到原站公布的总数。", "The reported source total has been reached.")
      : progress.terminal ? t("已记录原站末页。", "Final source page recorded.") : t("原站末页待确认。", "Final source page unconfirmed.");
    const gaps = progress.missing_positions ? t(`仍有 ${progress.missing_positions} 个位置待核对。`, `${progress.missing_positions} positions await confirmation.`) : "";
    const titles = progress.observed_titles < progress.recorded ?
      t(`已取得原站卡面标题 ${progress.observed_titles}/${progress.recorded} 个。`, `Source card titles confirmed for ${progress.observed_titles}/${progress.recorded} positions.`) : "";
    const sync = progress.originals_cached < progress.recorded ?
      ` <a data-nav href="${e(ctx.href("/search?verified=1"))}">${t("查看同步状态", "View sync status")}</a>` : "";
    return `<small class="resultsline" data-category-coverage>${e([inventory, boundary, gaps, titles].filter(Boolean).join(" "))}${sync}</small>`;
  }
  const coverage = batch.progress ? categoryCoverage(batch.progress) : batch.progress_deferred ?
    `<small class="resultsline" data-pending-coverage>${t("正在核对本机原图…", "Checking local originals…")}</small>` : "";
  const intro =
    type === "tag"
      ? t(
          `和「${term}」有关的表情、图片和动图。点开图片就能复制、下载，或挑一张做同款。`,
          `Explore reactions and images tagged “${term}”. Open an image to copy, download or remix it.`,
        )
      : t(
          `浏览${label}，点开任意素材即可复制、下载，查看来源和使用许可。`,
          `Browse ${label}. Open an image to copy it, download it or check its license.`,
        );
  const searchForm = formSearch(params.get("q") || "");
  const searchHead =
    searchForm +
    resultControls(ctx, h, pagePath) +
    `<div class="result-keywords"><h1>${e(label)}</h1>${suggestions.map((x) => h.chip("/search?q=" + encodeURIComponent(x.tag), x.tag)).join("")}${quantity}</div>`;
  let collectionFilter = "";
  if (group) {
    const q = new URLSearchParams(params),
      active = q.get("verified") === "1";
    q.delete("offset");
    if (active) q.delete("verified");
    else q.set("verified", "1");
    const count =
      ctx.catalogStats?.collections?.[term] ?? verifiedCount(group.rows);
    collectionFilter = `<a data-nav class="chip collection-verified ${active ? "active" : ""}" ${active ? 'aria-current="true"' : ""} href="${e(ctx.href(pagePath + (q.size ? "?" + q : "")))}">${e(t(`已核验同款 · ${count}`, `Verified matches · ${count}`))}</a>`;
  }
  const collectionHead =
    h.crumbs(type === "tag" ? term : label) +
    `<header class="collection-head"><h1>${e(label)}${type === "c" ? t(" · 在线复制、下载", " · Copy and download") : ""}</h1><p>${e(intro)}</p>${quantity}${collectionFilter}${coverage}${type === "tag" ? formSearch(term) : ""}</header>`;
  view.innerHTML =
    (search ? searchHead : collectionHead) +
    `<div data-results>${batch.items.length ? (batch.recorded_slots ? `<div class="card-grid">${batch.items.map(item => categorySlotCard(ctx,item)).join("")}</div>` : grid(batch.items)) : emptyReference || batch.recorded_slots ? "" : emptyResults}</div><div class="more-row"><button class="btn light" data-more ${(batch.has_more ?? offset < batch.total) ? "" : "hidden"}>${t("加载更多", "Load more")}</button><small data-more-status role="status"></small></div>`;
  if (search && params.get("q")?.trim()) {
    const { addRequestForm } = await import("./material-requests.js");
    addRequestForm(view, ctx, params.get("q").trim(), !batch.total);
  }
  function refreshCoverage(pending) {
    if (!pending) return;
    const request = new URLSearchParams({category:term, lang:ctx.lang, limit:"1", progress:"1"});
    api("/api/web/category-slots?" + request).then(({page}) => {
      if (pending.isConnected && page?.progress) pending.outerHTML = categoryCoverage(page.progress);
    }).catch(() => { if (pending.isConnected) pending.textContent = t("暂时无法读取本机原图统计。", "Local file counts are temporarily unavailable."); });
  }
  if (batch.progress_deferred) refreshCoverage(view.querySelector("[data-pending-coverage]"));
  if (search && params.get("verified") === "1" && !params.get("q")?.trim())
    showDemoProgress(ctx, view.querySelector("[data-results]"));
  if (search)
    view.querySelector("[data-search-form]").dataset.keepFilters = "true";
  if (batch.items.length >= 12) {
    const cta = h.link(
      "/match",
      `<strong>${t("给文章配表情？", "Illustrating an article?")}</strong><span>${t("粘贴正文，按段落挑图。", "Paste a draft to match images to paragraphs.")}</span><b>${t("去配图 →", "Illustrate →")}</b>`,
      "results-match",
    );
    view
      .querySelectorAll(".card-grid .mcard")[10]
      .insertAdjacentHTML("afterend", cta);
  }
  const list = view.querySelector("[data-results] .card-grid"),
    more = view.querySelector("[data-more]");
  async function appendPage(pageSize) {
    more.disabled = true;
    try {
      const next = await load(offset, pageSize);
      if (!view.isConnected) return;
      list.insertAdjacentHTML(
        "beforeend",
        next.items.map(item => next.recorded_slots ? categorySlotCard(ctx,item) : galleryCard(item)).join(""),
      );
      offset = next.next_offset ?? offset + next.items.length;
      displayed += next.items.length;
      view.dataset.listCount = String(displayed);
      if (next.recorded_slots && (next.total !== recorded || next.source_total !== reported)) {
        recorded = next.total;
        reported = next.source_total;
        view.querySelector("[data-result-count]").textContent = cardCount(recorded, reported);
        refreshCoverage(view.querySelector("[data-category-coverage], [data-pending-coverage]"));
      }
      more.hidden = !(next.has_more ?? offset < next.total) || !next.items.length;
      view.querySelector("[data-more-status]").textContent =
        t("已显示 ", "Showing ") + (next.recorded_slots ? displayed : offset) + "/" + next.total;
    } catch (err) {
      view.querySelector("[data-more-status]").textContent = err.message;
    } finally {
      more.disabled = false;
    }
  }
  more.onclick = () => appendPage();
  const reloadTopic = view.querySelector("[data-reload-topic]");
  if (reloadTopic) reloadTopic.onclick = () => ctx.navigate(pagePath);
  if (type === "tag" || (!batch.items.length && !emptyReference && !batch.recorded_slots)) {
    const other = h
      .diverse(balanced(items, 100), 7)
      .filter((x) => x.tag !== term)
      .slice(0, 6);
    view.insertAdjacentHTML(
      "beforeend",
      h.remix(
        first ? [first, ...items.filter((x) => x.id !== first.id)] : items,
      ) +
        h.section(
          t("继续逛话题", "Explore another topic"),
          h.cards(other),
          t("分类目录", "Category directory"),
          "/memes",
        ),
    );
  }
  if (type === "tag") {
    const sample = first
      ? h.link(h.perItem(first), e(h.title(first)))
      : t("图片详情", "an image detail page");
    view.insertAdjacentHTML(
      "beforeend",
      h.section(
        t("这个话题怎么用", "Using this topic"),
        h.faq([
          [
            t(
              "怎么使用这个话题里的图？",
              "How do I use an image from this topic?",
            ),
            t("打开具体图片，例如 ", "Open an image, such as ") +
              sample +
              t(
                "，便可以下载、复制或查看使用场景。",
                ", to download, copy, or see usage context.",
              ),
          ],
          [
            t("能换配文吗？", "Can I change the caption?"),
            t(
              "从单图详情进入制作器，会保留当前参考角色。",
              "Use Remix on a detail page to carry the reference into the studio.",
            ),
          ],
          [
            t("哪些图片允许商用？", "Which images allow commercial use?"),
            t(
              "在单张图片详情里查看许可证与署名要求，文章配图时可以选择仅使用可商用素材。",
              "Check the license and credits on each image detail page, or use the commercial-use filter when illustrating an article.",
            ),
          ],
        ]),
      ),
    );
  }
  view.dataset.listCount = String(displayed);
  if (savedList && view.isConnected) {
    while (displayed < previousCount && !more.hidden && view.isConnected) {
      const before = displayed;
      await appendPage(type === "c" ? undefined : Math.min(250, previousCount - displayed));
      if (before === displayed) break;
    }
    if (!view.isConnected) return label;
    if (previousCount > limit && !view.querySelector("[data-more-status]").textContent) {
      view.querySelector("[data-more-status]").textContent =
        t("已显示 ", "Showing ") + (batch.recorded_slots ? displayed : offset) + "/" + recorded;
    }
    const selector = savedList.titleLink ? "a.card-title" : "a.tile";
    const links = savedList.href ? view.querySelectorAll("[data-results] .mcard " + selector) : [];
    const exact = links[savedList.card];
    const link = exact && exact.getAttribute("href") === savedList.href
      ? exact : Array.from(links).find(a => a.getAttribute("href") === savedList.href);
    if (link) {
      link.focus({ preventScroll: true });
      window.scrollBy({ top: link.getBoundingClientRect().top - savedList.top, behavior: "instant" });
    } else if (Number.isFinite(savedList.y)) {
      window.scrollTo({ top: savedList.y, behavior: "instant" });
    }
  }
  return label;
}
async function chart(ctx, h) {
  const { view, t, e, api, grid, params } = ctx;
  const r = await api("/api/v1/trending");
  const tags = r.tags || [],
    fresh = r.rising || [],
    popular = r.items || [],
    name = t("热梗排行榜", "Trending charts");
  const empty = h.empty(
    t(
      "近期记录不足，榜单会随站内使用而更新。",
      "Recent activity is limited. The chart updates as people use the site.",
    ),
  );
  const sections = [
    ["top", t("近期热梗榜", "Weekly topics")],
    ["fresh", t("新晋热梗", "Rising topics")],
    ["memes", t("本周热门表情", "Popular images")],
  ];
  const stamp =
    typeof r.updated_at === "number"
      ? new Date(r.updated_at * (r.updated_at < 1e12 ? 1000 : 1))
      : new Date(r.updated_at);
  const when = Number.isNaN(stamp.getTime())
    ? ""
    : t("更新于 ", "Updated ") +
      new Intl.DateTimeFormat(ctx.lang === "en" ? "en-US" : "zh-CN", {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }).format(stamp);
  view.innerHTML =
    `<header class="discover-chart"><div><nav class="crumb">${h.link("/", t("首页", "Home"))} / ${name}</nav><span class="chart-period">${t("近七天动态", "Weekly activity")}</span><h1>${name}</h1><p>${t("最近流行哪些话题？看看站内的热搜、新晋热梗和常用表情。", "Explore the searches, rising topics and images trending in the library.")}</p><small>${e(when)} · ${t("统计最近 7 天", "Last seven days")}</small>${h.pills(sections.map(([id, n]) => `<a href="#${id}" class="chip">${e(n)}</a>`))}</div><div class="chart-leaders"><h2>${t("本周前三", "This week’s top three")}</h2>${tags.length ? h.rank(tags.slice(0, 3)) : empty}</div></header>` +
    `<div class="chart-columns"><section id="top"><h2>${e(sections[0][1])}</h2><p>${t("按近期站内搜索活动排序。", "Ranked by recent searches in this library.")}</p>${tags.length ? h.rank(tags) : empty}</section><aside><section id="fresh"><h2>${e(sections[1][1])}</h2><p>${t("近期搜索热度上升的话题", "Topics gaining interest")}</p>${fresh.length ? h.rank(fresh) : empty}</section>${h.link("/memes", t("浏览表情包大全 →", "Explore the sticker directory →"), "chart-browse")}</aside></div>` +
    h.section(
      sections[2][1],
      popular.length ? grid(popular.slice(0, 30)) : empty,
      t("浏览图库", "Browse library"),
      "/memes",
      "memes",
    ) +
    h.section(
      t("关于榜单", "About the charts"),
      h.faq([
        [
          t("热词如何排名？", "How do topics rank?"),
          t(
            "按图库话题的搜索活动排序，最近两天的访问权重较高。",
            "Topics rank by search activity, with additional weight given to the last two days.",
          ),
        ],
        [
          t("什么是新晋热词？", "Which topics are rising?"),
          t(
            "最近两天相比此前几天搜索更集中的话题会在这里出现。",
            "These topics have gained search activity over the last two days.",
          ),
        ],
        [
          t("哪里能找到相关表情？", "Where can I find related stickers?"),
          t(
            "点榜单里的话题可进入相应图库，再打开单张图片查看来源和许可。",
            "Open a topic to see its images, then open any image to inspect its source and license.",
          ),
        ],
      ]),
    );
  const tab = params.get("tab"),
    key = { stickers: "memes", rising: "fresh", top: "top" }[tab];
  if (key)
    requestAnimationFrame(() =>
      view.querySelector("#" + key)?.scrollIntoView(),
    );
  else scrollHash(view);
  return name;
}
async function detailView(ctx, h, id) {
  const { view, t, e, items, detail, grid, lang } = ctx;
  const item = await ctx.api("/api/v1/memes/" + encodeURIComponent(id));
  if (item.pending || item.sync_state) {
    const message = item.sync_state === "gone"
      ? t("原站已移除这个文件。", "The original file has been removed.")
      : item.sync_state === "unavailable"
        ? t("当前无法取得可正常打开的原文件。", "A readable copy of the original file is unavailable.")
        : t("已找到原站详情。原图正在排队保存到本机。", "The reference page was found. The original is queued for local download.");
    const refresh = item.pending ? `<button class="btn light" data-refresh-image>${t("刷新原图", "Refresh image")}</button> ` : "";
    view.innerHTML = `<div class="pagehead"><h1>${e(item.title)}</h1><p>${message}</p>${refresh}<a href="${e(item.reference_url)}" target="_blank" rel="noreferrer">${t("查看原站详情","View reference page")} ↗</a> · ${h.link("/search?verified=1", t("查看同步进度", "View sync progress"))}</div>`;
    view.querySelector("[data-refresh-image]")?.addEventListener("click", () => ctx.navigate("/meme/" + encodeURIComponent(id)));
    return item.title;
  }
  const name = await detail(view, item.id, item);
  if (item.src.startsWith("/media/")) return name;
  const tags = [...new Set([...(item.tags || []), ...(item.tags_en || [])])],
    words = new Set(tags.map((s) => s.toLowerCase()));
  const related = items
    .filter((x) => x.id !== item.id)
    .map((row) => ({
      row,
      score:
        [...new Set([...(row.tags || []), ...(row.tags_en || [])])].filter(
          (x) => words.has(x.toLowerCase()),
        ).length *
          4 +
        (row.category === item.category ? 2 : 0) +
        (row.kind === item.kind ? 1 : 0),
    }))
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score)
    .slice(0, 12)
    .map((x) => x.row);
  const category = cats[item.category]
    ? t(...cats[item.category])
    : item.category;
  const crumb = view.querySelector(".crumb");
  if (crumb)
    crumb.outerHTML = h.crumbs(
      name,
      h.link("/c/" + encodeURIComponent(item.category), e(category)),
    );
  if (crumb) {
    const nav = view.querySelector(".crumb");
    nav.lastElementChild?.remove();
    nav.lastElementChild?.remove();
  }
  const detailInfo = view.querySelector(".detail-info");
  const heading = detailInfo?.querySelector("h1");
  if (heading) {
    detailInfo.prepend(heading);
    const preview = view.querySelector(".detail-img");
    if (item.kind === "gif")
      preview.insertAdjacentHTML(
        "beforeend",
        '<span class="typebadge">GIF</span>',
      );
    const muted = detailInfo.querySelector(".muted");
    if (muted)
      muted.insertAdjacentHTML(
        "afterend",
        `<p>${e((lang === "en" ? item.alt_en : item.alt) || "")}</p>`,
      );
    const currentTags = detailInfo.querySelector(".chips");
    if (currentTags)
      currentTags.innerHTML = tags
        .slice(0, 26)
        .map((tag) => h.chip(h.perTag(tag), tag))
        .join("");
    const remake = detailInfo.querySelector(".detail-actions [data-nav]");
    const actions = detailInfo.querySelector(".detail-actions");
    if (remake && actions) {
      remake.className = "btn detail-remake";
      remake.innerHTML =
        ctx.icon("spark") +
        t("做同款 · 换成你的配文", "Remix with your caption");
      actions.insertAdjacentElement("afterend", remake);
      const fav = actions.querySelector("[data-fav]");
      fav?.insertAdjacentText("beforeend", t("收藏", "Save"));
    }
  }
  const source = item.reference_url || "";
  const sourceLink = /^https:\/\/memecub\.com\//.test(source)
    ? `<a href="${e(source)}" target="_blank" rel="noreferrer">${t("对照原站图片", "View the reference image")}</a>`
    : "";
  view
    .querySelector(".license-note")
    ?.insertAdjacentHTML(
      "beforeend",
      `<div class="discover-license-meta"><div>${t("格式", "Format")} <strong>${e(formats[item.kind] ? t(...formats[item.kind]) : item.kind)}</strong></div><div>${t("商用标记", "Commercial use")} <strong>${item.commercial ? t("可按许可商用", "Allowed under its license") : t("未标记为可商用", "Not marked for commercial use")}</strong></div>${sourceLink}</div>`,
    );
  view.querySelector(".shelf-after")?.remove();
  view
    .querySelector(".detail")
    ?.insertAdjacentHTML(
      "afterend",
      related.length
        ? h.section(t("相关表情", "Related reactions"), grid(related))
        : "",
    );
  return name;
}
async function renderDiscovery(ctx) {
  const h = helpers(ctx),
    type = ctx.page;
  const part = ctx.path.split("/")[2],
    term = part ? decodeURIComponent(part) : "";
  ctx.view.classList.add(
    "disc-surface",
    "disc-" + (type || (ctx.params.toString() ? "search" : "home")),
  );
  if (!type)
    return ctx.params.toString()
      ? resultView(ctx, h, "search", "")
      : home(ctx, h);
  if (type === "memes" && !ctx.params.toString()) return directory(ctx, h);
  if (type === "meme") return detailView(ctx, h, term);
  if (type === "trending") return chart(ctx, h);
  return resultView(ctx, h, type === "memes" ? "search" : type, term);
}

export { renderDiscovery };
