import { galleryTile, gifPosterPath } from "./gif-preview.js";
import { readShowcase, showExamplePairs } from "./demo-showcase.js";
import { mountMaterialFolders } from "./material-folders.js";
import { watchGeneration, downloadPreview } from "./generation-progress.js";
import { appPath, siteUrl } from "./site-url.js";
const drafts = new Map();
const pendingGenerations = new Map();
const articleDraftKey = "moodisle-article:" + siteUrl("/");
function articleDraft(uid) {
  let draft = drafts.get("match");
  try { draft ||= JSON.parse(sessionStorage.getItem(articleDraftKey)); } catch {}
  return draft?.uid === uid ? draft : {};
}
function storeArticleDraft(draft) {
  drafts.set("match", draft);
  try { sessionStorage.setItem(articleDraftKey, JSON.stringify(draft)); } catch {}
}
function forgetArticleDraft() {
  drafts.delete("match");
  try { sessionStorage.removeItem(articleDraftKey); } catch {}
}
function matchableLines(article) {
  let fence = "", count = 0;
  for (const line of article.split(/\r\n|[\n\r\v\f\u001c-\u001e\u0085\u2028\u2029]/)) {
    const text = line.trim();
    const marker = text.match(/^(```|~~~)/)?.[0];
    if (marker) {
      if (!fence || fence === marker) fence = fence ? "" : marker;
    } else if (!fence && [...text].length >= 3 && !/^(#|\||!\[)/.test(text)) count++;
  }
  return count;
}
let matchResetTimer;
export function clearPrivateDrafts() {
  drafts.clear();
  pendingGenerations.clear();
  forgetArticleDraft();
}
const escape = (value = "") =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const src = (value) =>
  /^(?:\/(?!\/)|https?:\/\/|data:image\/(?:png|jpeg|gif|webp);base64,)/i.test(
    String(value || ""),
  )
    ? escape(siteUrl(value))
    : "";
const localPath = (value) =>
  /^\/(?!\/)[a-z0-9/_?=&%.+~-]*$/i.test(value || "") ? value : "/dashboard";
const dateText = (value, lang) => {
  if (!value) return "—";
  const d = new Date(
    typeof value === "number" && value < 1e12 ? value * 1000 : value,
  );
  return Number.isNaN(d.getTime())
    ? String(value)
    : new Intl.DateTimeFormat(lang === "en" ? "en-US" : "zh-CN", {
        month: "short",
        day: "numeric",
        year: "numeric",
      }).format(d);
};
const size = (value) => Number(value || 0).toLocaleString();
const heading = (title, description = "") =>
  '<header class="wb-heading"><h1>' +
  escape(title) +
  "</h1>" +
  (description ? "<p>" + escape(description) + "</p>" : "") +
  "</header>";
const field = (label, control, hint = "") =>
  '<label class="wb-field"><span>' +
  escape(label) +
  "</span>" +
  control +
  (hint ? "<small>" + escape(hint) + "</small>" : "") +
  "</label>";
const icon = (symbol) =>
  '<span class="wb-icon" aria-hidden="true">' + symbol + "</span>";
const priceTag = (text) => '<span class="wb-tag">' + escape(text) + "</span>";
const selectOpt = (key, label, selected) =>
  '<option value="' +
  escape(key) +
  '"' +
  (selected === key ? " selected" : "") +
  ">" +
  escape(label) +
  "</option>";
function readImage(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}
async function clipboard(text) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const t = document.createElement("textarea");
  t.value = text;
  t.className = "wb-copy-input";
  document.body.append(t);
  t.select();
  const ok = document.execCommand("copy");
  t.remove();
  if (!ok) throw new Error("Clipboard unavailable");
}
export async function renderWorkbench({
  page,
  root,
  lang,
  params,
  api,
  navigate,
  notify,
  refreshUser,
  favoriteLogin,
  user,
  items = [],
}) {
  clearTimeout(matchResetTimer);
  const t = (zh, en) => (lang === "en" ? en : zh);
  const w = document.createElement("section");
  w.className = "wb wb-" + page;
  root.replaceChildren(w);
  const $ = (selector) => w.querySelector(selector);
  const all = (selector) => Array.from(w.querySelectorAll(selector));
  const post = (path, body = {}) => api(path, { method: "POST", body });
  let retry = null;
  async function submitWork(path, body, onRequest) {
    const data = JSON.stringify(body);
    const generating = path === "/api/v1/generate";
    const pending = generating ? pendingGenerations.get(data) : null;
    const shared = pending && pending.uid === user.id ? pending : null;
    if (shared) retry = { data, path, key: shared.key };
    else if (!retry || retry.data !== data || retry.path !== path)
      retry = {
        data,
        path,
        key: crypto.randomUUID
          ? crypto.randomUUID()
          : Date.now() + "-" + Math.random().toString(36).slice(2),
      };
    onRequest?.(retry.key);
    const response = shared?.response ?? api(path, {
      method: "POST",
      body,
      headers: { "Idempotency-Key": retry.key },
    });
    if (generating && !shared) pendingGenerations.set(data, { uid: user.id, key: retry.key, response });
    try {
      const result = await response;
      retry = null;
      return result;
    } finally {
      if (generating && pendingGenerations.get(data)?.response === response) pendingGenerations.delete(data);
    }
  }
  const label = (item) =>
    lang === "en" ? item.title_en || item.title : item.title;
  const go = (path, text, cls = "wb-link") =>
    '<button type="button" class="' +
    cls +
    '" data-dest="' +
    escape(path) +
    '">' +
    escape(text) +
    "</button>";
  const state = (title, body, action = "") =>
    '<div class="wb-empty"><div class="wb-empty-mark" aria-hidden="true">✳</div><h3>' +
    escape(title) +
    "</h3><p>" +
    escape(body) +
    "</p>" +
    action +
    "</div>";
  const info = '<p class="wb-feedback" data-feedback aria-live="polite"></p>';
  const ret = "/" + page + (params.toString() ? "?" + params.toString() : "");
  const loginPath = "/login?next=" + encodeURIComponent(ret);
  const active = () => w.isConnected;
  const feedback = (error = "", target = "[data-feedback]") => {
    const e = $(target);
    if (e) {
      e.textContent = error instanceof Error ? error.message : String(error);
      e.classList.toggle("is-error", !!error);
    }
  };
  w.addEventListener("click", async (e) => {
    const dest = e.target.closest("[data-dest]");
    if (dest && w.contains(dest)) {
      e.preventDefault();
      navigate(dest.dataset.dest);
    }
  });
  function authMessage() {
    return state(
      t("登录后查看", "Sign in to continue"),
      t(
        "使用账号保存作品、同步收藏和查看用量。",
        "Save your work, sync favorites and view usage with an account.",
      ),
      go(loginPath, t("登录 / 注册", "Sign in / Create account"), "wb-primary"),
    );
  }
  function mediaCard(item, extra = "") {
    const route = "/meme/" + encodeURIComponent(item.id);
    const name = label(item), title = escape(name);
    const detail = siteUrl((lang === "zh" ? "/zh" : "") + route);
    const preview = gifPosterPath(item)
      ? galleryTile(item, detail, name, escape, t) + `<a data-nav href="${escape(detail)}"><strong>${title}</strong></a>`
      : `<button type="button" data-dest="${escape(route)}"><img loading="lazy" src="${src(item.src)}" alt="${title}"><strong>${title}</strong></button>`;
    const tools = extra ? '<div class="wb-media-tools">' + extra + '</div>' : "";
    return '<article class="wb-media">' + preview + tools + '</article>';
  }
  function pending(btn, on) {
    if (on) {
      btn.dataset.prior = btn.textContent;
      btn.textContent = t("处理中…", "Working…");
      btn.disabled = true;
    } else if (btn.isConnected) {
      btn.textContent = btn.dataset.prior;
      btn.disabled = false;
    }
  }
  function setLoading() {
    w.innerHTML =
      '<p class="wb-loading" role="status">' +
      t("正在加载…", "Loading…") +
      "</p>";
  }
  function accountLine() {
    return user
      ? "<span>" +
          t("可用额度", "Available credits") +
          " <strong>" +
          size(user.credits) +
          "</strong></span>"
      : "<span>" + t("提交前需登录", "Sign in to submit") + "</span>";
  }
  function plansView(p) {
    return Array.isArray(p) ? p : p?.items || [];
  }
  const money = (o) => (o.currency === "USD" ? "US$" : "¥") + o.price;
  function offerButton(o) {
    if (o.id === "free")
      return go(
        user ? "/dashboard" : "/login?mode=register",
        user ? t("查看我的账户", "My account") : t("免费注册", "Register free"),
        "wb-secondary",
      );
    if (!o.available) return "";
    if (!user)
      return go(
        "/login?mode=signup&next=" +
          encodeURIComponent(
            "/pricing?period=" + (o.interval === "year" ? "year" : "month"),
          ),
        o.interval === "once"
          ? t("购买 ", "Buy ") + money(o)
          : t("开通 ", "Choose ") + o.name,
        "wb-primary",
      );
    const gated = o.interval === "once" && user?.plan === "free";
    return (
      '<button type="button" class="wb-primary" data-checkout="' +
      escape(o.id) +
      '" ' +
      (o.manage ? "data-manage " : "") +
      (o.upgrade_price != null ? "data-upgrade " : "") +
      (!o.available || gated ? "disabled" : "") +
      ">" +
      (!o.available
        ? t("暂未开放付款", "Checkout unavailable")
        : o.manage
          ? t("管理订阅", "Manage subscription")
          : gated
            ? t("需付费套餐", "Paid plan required")
            : o.upgrade_price != null
              ? t("立即升级 · 补 ¥", "Upgrade now · ¥") + o.upgrade_price
              : o.interval === "once"
                ? t("购买额度包", "Buy pack")
                : user?.plan === o.tier
                  ? t("延长套餐", "Extend plan")
                  : t("选择套餐", "Choose plan")) +
      "</button>"
    );
  }
  function packOffers(packs) {
    return (
      '<section class="wb-pack-group"><h2>' +
      t("额外额度包", "Extra credit packs") +
      "</h2><p>" +
      t(
        "付费套餐可加购。额外额度持续保留，消费时优先使用套餐额度。",
        "Available with a paid plan. Packs carry over; monthly credits are used first.",
      ) +
      '</p><div class="wb-pack-grid">' +
      packs
        .map(
          (o) =>
            '<article class="wb-panel"><h3>' +
            size(o.credits) +
            t(" 额度", " credits") +
            "</h3><p>" +
            money(o) +
            "</p>" +
            offerButton(o) +
            "</article>",
        )
        .join("") +
      "</div></section>"
    );
  }
  function bindCheckout(returnTo) {
    all("[data-checkout]").forEach(
      (b) =>
        (b.onclick = async () => {
          if (!user) {
            navigate("/login?next=" + encodeURIComponent(returnTo));
            return;
          }
          pending(b, true);
          feedback();
          try {
            const r = await post(
              b.hasAttribute("data-manage")
                ? "/api/billing/portal"
                : "/api/checkout",
              {
                plan: b.dataset.checkout,
                lang,
                upgrade: b.hasAttribute("data-upgrade"),
              },
            );
            const u = new URL(r.url);
            if (u.protocol !== "https:")
              throw Error(t("支付链接无效", "Invalid checkout link"));
            location.assign(u.href);
          } catch (err) {
            feedback(err);
            pending(b, false);
          }
        }),
    );
  }
  function faq(entries) {
    return (
      '<section class="wb-faq"><h2>' +
      t("常见问题", "Questions") +
      "</h2>" +
      entries
        .map(
          ([q, a]) =>
            "<details><summary>" +
            escape(q) +
            "</summary><p>" +
            escape(a) +
            "</p></details>",
        )
        .join("") +
      "</section>"
    );
  }
  const freeMatchOffer = t("免费账号每天可用 3 次文章 AI 配图", "Free accounts get 3 AI article matches per day");
  const matchFAQ = () =>
    faq([
      [
        t("支持什么格式？", "Which formats can I paste?"),
        t(
          "粘贴普通文本或 Markdown。配图会插在选中的段落后面，原有文字会保留。",
          "Paste plain text or Markdown. Illustrations are added after selected lines while keeping the original text.",
        ),
      ],
      [
        t("文章配图怎么计费？", "How much does article matching cost?"),
        t(
          "免费账号每天可用 3 次 AI 配图，每次成功配到图片算 1 次，不扣积分。次数在北京时间零点恢复。付费账号和本地匹配按实际插入张数计费，每张 20 额度。",
          "Free accounts get 3 AI matches per day. Each run that places images uses one match and costs no credits. Matches reset at midnight Beijing time (UTC+8). Paid accounts and local matching use 20 credits per image placed.",
        ),
      ],
      [
        t("可以筛选商用素材吗？", "Can I restrict commercial use?"),
        t(
          "勾选商用筛选，匹配范围会缩小到具有明确商用许可的图片。需署名的图片在导出时会附署名。",
          "Enable the commercial filter to use images with documented permissions. Required credits appear in the export.",
        ),
      ],
    ]);
  const matchSteps = () =>
    '<ol class="wb-how">' +
    [
      [
        t("粘贴文章", "Paste your draft"),
        t(
          "保留段落或 Markdown 格式。",
          "Keep paragraphs or Markdown formatting.",
        ),
      ],
      [
        t("挑选配图", "Match reactions"),
        t(
          "选择数量，可限定商用素材。",
          "Choose the number of images and license filter.",
        ),
      ],
      [
        t("复制成稿", "Copy the result"),
        t(
          "预览插图位置并导出 Markdown。",
          "Review the placement and export Markdown.",
        ),
      ],
    ]
      .map(
        ([a, b], i) =>
          "<li><b>" +
          String(i + 1) +
          "</b><div><strong>" +
          a +
          "</strong><span>" +
          b +
          "</span></div></li>",
      )
      .join("") +
    "</ol>";
  const samples = [
    [
      "clockout-cat",
      "今天就到这",
      "Done for today",
      "猫戴上墨镜，收起电脑准备准时下班。",
      "A cat puts on sunglasses and closes the laptop before leaving.",
      "sticker",
    ],
    [
      "roger-pigeon",
      "收到，安排",
      "Roger that",
      "蓝鸽抬头敬礼，认真接下新任务。",
      "A blue pigeon salutes and accepts the assignment.",
      "comic",
    ],
    [
      "blank-frog",
      "我再想想",
      "Let me think",
      "青蛙放空，头顶飘出几个问号。",
      "A frog stares into space with question marks overhead.",
      "sticker",
    ],
    [
      "coffee-otter",
      "续一口电",
      "Time to recharge",
      "水獭双手捧着咖啡，刚醒来打了个哈欠。",
      "An otter holds a coffee cup and yawns.",
      "poster",
    ],
    [
      "love-rabbit",
      "爱心已送达",
      "Sending love",
      "兔子抱着爱心，小心翼翼地递给朋友。",
      "A rabbit offers a heart to its friend.",
      "sticker",
    ],
    [
      "angry-duck",
      "我要发言",
      "Objection!",
      "鸭子拍桌举翅，想要参加讨论。",
      "A duck raises a wing to join the conversation.",
      "comic",
    ],
  ];
  const sampleImages = samples.map(([id, title, title_en]) =>
    items.find(item => item.id === id) || {id, title, title_en, src: "/assets/" + id + (id === "love-rabbit" ? ".gif" : ".webp")});
  const matchTitle = () => t("粘贴文章，给段落配上表情包。", "Find the right reaction for your article.");
  const matchDescription = () => t("找出适合插图的句子，从图库里选图放进文章，复制 Markdown 就能发布。", "Find the moments that call for a reaction, place images in your draft, and copy the finished Markdown.");
  function renderMatchIntro(demoImages) {
    const story = [
      ["yxmlsn1w2es0", t("闹钟响了三遍，还是得爬起来去上班。", "On the third alarm, I finally got up for work."), t("打工人", "At work")],
      ["ety66u17s2y8", t("同事说需求很简单，下班之前就要交。", "A colleague called it a small request and wanted it by the end of the day."), t("无语", "Speechless")],
      ["kj2szio27x29", t("六点一到，合上电脑，今天准点回家。", "At six I closed my laptop and headed home on time."), t("下班", "Clocking out")],
    ].map(([id, line, mood], i) => {
      const preview = demoImages?.[i];
      const referenceId = preview?.reference_id || id;
      const material = items.find(item => item.reference_id === referenceId || item.id === referenceId);
      const image = preview ? {
        ...material, ...preview, attribution_required: true,
        credit: material?.credit || `[${t("素材来源", "Image source")}](https://memecub.com/${lang === "zh" ? "zh/" : ""}meme/${encodeURIComponent(referenceId)})`,
      } : material || sampleImages.find(item => item.id === ["coffee-otter", "blank-frog", "clockout-cat"][i]);
      return { image, line, mood };
    }).filter(p => p.image);
    const title = t("周一的工作日记", "A Monday at work");
    const stages = [t("粘贴文章", "Paste draft"), t("标记情绪", "Find reactions"), t("插入配图", "Place images")];
    const copyLabel = t("复制 Markdown", "Copy Markdown");
    w.innerHTML = `<div class="wb-match-intro"><section>${heading(matchTitle(), matchDescription())}
      <ul class="wb-benefits"><li>${freeMatchOffer}</li>
      <li>${t("支持纯文本和 Markdown，保留文章段落", "Paste text or Markdown and keep your paragraphs")}</li>
      <li>${t("可以只选允许商用的图片", "Limit results to commercially licensed images")}</li></ul>
      <div class="wb-button-row">${go("/login?mode=register&next=%2Fmatch", t("免费注册，开始配图", "Sign up for free"), "wb-primary")}
      ${go(loginPath, t("已有账号？登录", "Already a member? Sign in"), "wb-link")}</div></section>
      <section class="wb-demo" aria-label="${t("文章配图示例","Article matching demo")}">
      <div class="match-demo-bar"><i aria-hidden="true"></i><b>${title}.md</b></div>
      <div class="wb-demo-tabs" role="group" aria-label="${t("查看示例步骤","Example steps")}">
      ${stages.map((name,i) => `<button type="button" data-step="${i}"><b>${i+1}</b> ${name}</button>`).join("")}</div>
      <div class="match-demo-content"><h2>${title}</h2>${story.map(p => `<div class="wb-demo-line"><div><p>${escape(p.line)}</p>
      <span class="wb-position">${escape(p.mood)}</span></div><img src="${src(p.image.src)}" alt="${escape(label(p.image))}"></div>`).join("")}</div>
      <div class="match-demo-foot"><span data-demo-progress></span><button data-demo-copy>${copyLabel}</button></div></section></div>
      ${matchSteps()}${matchFAQ()}`;
    const steps = all("[data-step]"), rows = all(".wb-demo-line"), copyButton = $("[data-demo-copy]");
    let timer;
    function show(phase, placed = 0) {
      steps.forEach((button, i) => button.setAttribute("aria-pressed", String(i === phase)));
      rows.forEach((row, i) => {
        row.classList.toggle("marked", phase > 0);
        row.classList.toggle("placed", phase === 2 && i < placed);
      });
      $("[data-demo-progress]").textContent = phase < 2 ? stages[phase] : t("已插入 ", "Placed ") + placed + t(" 张配图", " images");
      copyButton.disabled = placed !== rows.length;
    }
    steps.forEach((button, i) => button.onclick = () => { clearTimeout(timer); show(i, i === 2 ? rows.length : 0); });
    function play(frame) {
      if (!active()) return;
      show(Math.min(frame, 2), Math.max(frame - 1, 0));
      if (frame < rows.length + 1) timer = setTimeout(() => play(frame + 1), frame < 2 ? 950 : 480);
    }
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) show(2, rows.length);
    else play(0);
    copyButton.onclick = async () => {
      const text = "# " + title + "\n\n" + story.map(({line, image}) => line + "\n\n![" + label(image) + "](" + new URL(siteUrl(image.original_src || image.src), location.origin).href + ")" + (image.attribution_required && image.credit ? "\n\n" + image.credit : "")).join("\n\n");
      try { await clipboard(text); copyButton.textContent = t("已复制", "Copied"); }
      catch { notify(t("浏览器未允许复制。", "Clipboard access is unavailable.")); }
    };
  }
  try {
    if (page === "login") {
      const next = appPath(localPath(params.get("next"))).replace(
        /^\/(?:zh|en)(?=\/)/,
        "",
      );
      if (user) {
        navigate(next.startsWith("/login") ? "/dashboard" : next, true);
        return;
      }
      const [options, showcase] = await Promise.all([api("/api/auth/options"), readShowcase(lang)]);
      if (!active()) return;
      let mode = ["signup", "register"].includes(params.get("mode"))
        ? "signup"
        : "login";
      let address = "",
        codeSent = false;
      const providers = new Set(options.providers || []);
      const socialQuery = new URLSearchParams({ lang, next });
      const destination = new URL(next, location.origin);
      const opensFolders = destination.pathname === "/library" && destination.searchParams.get("tab") === "folders";
      const folderSubtitle = t("登录后即可打开我的素材夹，整理收藏或选图配文章。", "Sign in to open your folders, organize favorites and illustrate an article.");
      const fallbackAuthArt = sampleImages.slice(0, 3);
      const passwordInput = (name, title, isNew) =>
        '<input aria-label="' +
        escape(title) +
        '" placeholder="' +
        escape(title) +
        '" type="password" name="' +
        name +
        '" required ' +
        (isNew ? 'minlength="8"' : "") +
        ' maxlength="256" autocomplete="' +
        (isNew ? "new-password" : "current-password") +
        '">';
      const switchMode = (target, text) =>
        '<button type="button" data-auth-mode="' +
        target +
        '">' +
        text +
        "</button>";
      function authForm() {
        const signup = mode === "signup",
          password = mode === "login",
          recover = mode === "recover";
        const emailOnly = !signup && !password;
        const enabled =
          !emailOnly || (recover ? options.recovery : options.login_code);
        const title = signup
          ? t("免费注册梗屿", "Join Moodisle for free")
          : recover
            ? t("重置密码", "Reset your password")
            : t("登录梗屿", "Sign in to Moodisle");
        const subtitle = recover
          ? t(
              "用注册邮箱验证身份并设置新密码。",
              "Verify your account email and set a new password.",
            )
          : favoriteLogin ? favoriteLogin.subtitle : opensFolders ? folderSubtitle : t(
              "注册即享每月 1,000 免费额度，开始创作你的表情。",
              "Create an account for 1,000 free monthly credits and start making reactions.",
            );
        const providerButton = (id, name) =>
            '<a class="studio-provider" href="' +
            escape(siteUrl(`/api/auth/${id}/start?${socialQuery}`)) +
            '"><span class="studio-provider-mark" aria-hidden="true">' +
            (id === "google" ? "G" : "◉") +
            "</span>" +
            t("使用 " + name + " 继续", "Continue with " + name) +
            "</a>";
        w.innerHTML =
          '<div class="studio-auth-layout"><section class="studio-auth-main"><div class="wb-auth-card">' +
          heading(title, subtitle) +
          (recover || !providers.size
            ? ""
            : '<div class="studio-providers">' +
              (providers.has("google") ? providerButton("google", "Google") : "") +
              (providers.has("github") ? providerButton("github", "GitHub") : "") +
              '</div><div class="studio-divider"><span>' +
              t("或使用邮箱", "or use email") +
              "</span></div>") +
          '<form class="wb-form"><input aria-label="' +
          t("邮箱", "Email") +
          '" placeholder="' +
          t("邮箱", "Email address") +
          '" name="email" required maxlength="254" autocomplete="email" type="email" value="' +
          escape(address) +
          '">' +
          (password || signup
            ? passwordInput(
                "password",
                signup
                  ? t(
                      "设置密码（至少 8 位）",
                      "Choose a password (8+ characters)",
                    )
                  : t("密码", "Password"),
                signup,
              )
            : "") +
          (signup
            ? passwordInput(
                "confirm_password",
                t("确认密码", "Confirm password"),
                true,
              )
            : "") +
          (codeSent
            ? '<input name="code" aria-label="' +
              t("六位验证码", "Six-digit code") +
              '" placeholder="' +
              t("六位验证码", "Six-digit code") +
              '" required maxlength="6" inputmode="numeric" pattern="[0-9]{6}" autocomplete="one-time-code">'
            : "") +
          (recover && codeSent
            ? passwordInput(
                "password",
                t("新密码（至少 8 位）", "New password (8+ characters)"),
                true,
              )
            : "") +
          info +
          '<button class="wb-primary" type="submit">' +
          (password
            ? t("登录", "Sign in")
            : signup && (!options.signup_code || codeSent)
              ? t("创建账号", "Create account")
              : codeSent
                ? recover
                  ? t("重置密码", "Reset password")
                  : t("验证并登录", "Verify and sign in")
                : t("发送验证码", "Send a code")) +
          "</button></form>" +
          '<div class="studio-auth-links">' +
          (signup
            ? switchMode(
                "login",
                t("已有账号？登录", "Have an account? Sign in"),
              )
            : password
              ? switchMode(
                  "signup",
                  t("没有账号？立即注册", "No account? Sign up"),
                )
              : switchMode("login", t("用密码登录", "Use a password"))) +
          "<span>" +
          (password
            ? switchMode(
                "code",
                t(
                  "忘记密码？用验证码登录",
                  "Forgot password? Use an email code",
                ),
              )
            : signup
              ? switchMode("code", t("用邮箱验证码登录", "Use an email code"))
              : mode === "code"
                ? switchMode("recover", t("重置密码", "Reset password"))
                : "") +
          "</span></div>" +
          '<div class="studio-auth-legal">' +
          t("继续即表示你同意", "By continuing, you agree to the ") +
          go("/terms", t("服务条款", "Terms")) +
          " · " +
          go("/privacy", t("隐私政策", "Privacy")) +
          "</div></div></section>" +
          '<aside class="studio-auth-art"><h2>' +
          t("注册后你可以", "With your Moodisle account") +
          "</h2><ul><li>" +
          t("每月领取 1,000 免费额度", "Use 1,000 free credits every month") +
          "</li><li>" +
          t(
            "收藏表情，随时回到你的私人图库",
            "Keep your favorites in a private library",
          ) +
          "</li><li>" +
          t(
            "用角色参考图和配文创作自己的表情",
            "Remix characters with your own captions",
          ) +
          "</li><li>" +
          t(
            "为文章段落匹配合适的插图",
            "Find the right illustration for each paragraph",
          ) +
          '</li></ul><div class="studio-auth-samples">' +
          (showcase?.[signup ? "register" : "login"] || fallbackAuthArt)
            .map(
              (a) =>
                '<img src="' + src(a.src) + '" alt="' + escape(label(a)) + '">',
            )
            .join("") +
          "</div><small>" +
          t("梗屿 · 表情创作工作室", "Moodisle · Reaction studio") +
          "</small></aside></div>";
        if (!recover && !favoriteLogin) $(".wb-heading p").dataset.mobileIntro = opensFolders ? folderSubtitle : t(
          "注册即享每月 1,000 免费额度，无需绑卡。", "Get 1,000 free monthly credits. No card required.");
        const form = $("form");
        all("[data-auth-mode]").forEach(
          (b) =>
            (b.onclick = () => {
              address = form.elements.email.value;
              mode = b.dataset.authMode;
              codeSent = false;
              const url = new URL(location.href);
              if (mode === "signup") url.searchParams.set("mode", "signup");
              else url.searchParams.delete("mode");
              history.replaceState(history.state, "", url);
              authForm();
            }),
        );
        form.onsubmit = async (e) => {
          e.preventDefault();
          const b = form.querySelector("[type=submit]");
          if (b.disabled) return;
          pending(b, true);
          feedback();
          try {
            const values = Object.fromEntries(new FormData(form));
            if (!enabled) {
              feedback(
                t(
                  "本站尚未启用验证码邮件。请使用密码登录，或联系支持。",
                  "Email codes are unavailable. Use a password or contact support.",
                ),
              );
              $("[data-feedback]").insertAdjacentHTML(
                "beforeend",
                " " + go("/contact", t("联系支持", "Contact support")),
              );
              return;
            }
            if (signup && values.password !== values.confirm_password)
              throw Error(
                t("两次输入的密码不同。", "The passwords do not match."),
              );
            const endpoint = signup
              ? "/api/auth/email/signup/"
              : recover
                ? "/api/auth/recovery/"
                : "/api/auth/email/login/";
            if ((emailOnly || (signup && options.signup_code)) && !codeSent) {
              await post(endpoint + "request", { email: values.email });
              if (!active() || !form.isConnected) return;
              address = values.email;
              codeSent = true;
              authForm();
              if (signup) {
                $("form").elements.password.value = values.password;
                $("form").elements.confirm_password.value =
                  values.confirm_password;
              }
              $("form").elements.email.readOnly = true;
              $("form").elements.code.focus();
              notify(
                t(
                  "符合条件的邮箱将收到验证码，十分钟内有效。",
                  "Eligible addresses receive a code valid for ten minutes.",
                ),
              );
              return;
            }
            const signedIn = await post(
              signup
                ? "/api/register"
                : password
                  ? "/api/login"
                  : endpoint + "confirm",
              values,
            );
            if (recover) {
              mode = "login";
              codeSent = false;
              authForm();
              notify(
                t(
                  "密码已更新，请重新登录。",
                  "Password updated. Please sign in.",
                ),
              );
            } else {
              await refreshUser();
              if (active()) {
                favoriteLogin?.confirmed(signedIn.user?.id ?? signedIn.user_id);
                navigate(next.startsWith("/login") ? "/dashboard" : next, true);
              }
            }
          } catch (err) {
            feedback(err);
          } finally {
            pending(b, false);
          }
        };
      }
      authForm();
      const authError = params.get("auth_error");
      if (authError) {
        const messages = {
          cancelled: t("已取消授权。你可以重新登录，或使用邮箱。", "Authorization cancelled. Try again or use your email."),
          email: t("请先在第三方账号中验证主邮箱，再重新登录。", "Verify your primary email with the provider, then try again."),
          existing: t("这个邮箱已经注册，请使用原来的方式登录。", "This email already has an account. Use its original sign-in method."),
          expired: t("这次登录已失效，请重新开始登录。", "This sign-in attempt has expired. Please start again."),
        };
        feedback(Object.hasOwn(messages, authError) ? messages[authError] :
          t("第三方登录暂时不可用，请重试或使用邮箱。", "Provider sign-in is unavailable. Try again or use your email."));
      }
      return;
    }
    if (page === "generate") {
      setLoading();
      const [me, showcase] = await Promise.all([api("/api/me"), readShowcase(lang)]);
      if (!active()) return;
      const presets = Array.isArray(items) ? [...items] : [],
        requested = params.get("ref") || "";
      const showcaseIds = [
        ...(requested && !requested.startsWith("work-") ? [requested] : []),
        ...(showcase?.cases || []).map(example => example.ref),
        ...(showcase?.ideas || []).map(example => example.template_id),
      ];
      const missing = [...new Set(showcaseIds)].filter(id =>
        !presets.some(item => item.id === id || item.reference_id === id || item.aliases?.includes(id))
      );
      if (missing.length) {
        const extra = await Promise.all(missing.map(id =>
          api("/api/v1/memes/" + encodeURIComponent(id)).catch(() => null)
        ));
        if (!active()) return;
        presets.push(...extra.filter(Boolean));
      }
      if (
        requested.startsWith("work-") &&
        !presets.some((i) => i.id === requested)
      ) {
        presets.unshift(
          await api("/api/v1/memes/" + encodeURIComponent(requested)),
        );
        if (!active()) return;
      }
      const saved = drafts.get("generate") || {},
        prior = saved.ref === requested ? saved : {};
      let selected = prior.selected ?? requested,
        uploaded = prior.uploaded || "",
        uploadName = prior.uploadName || "";
      let built = null,
        busy = false,
        creditBalance = Number(me.user?.credits || 0);
      const generationCost = Number(me.generation_cost || 500);
      const insufficient = () =>
        Boolean(user && mode === "ai" && creditBalance < generationCost);
      const findItem = (id) => presets.find((art) => art.id === id || art.reference_id === id || art.aliases?.includes(id));
      const aiStyles = { "3d": "3D character", anime: "anime illustration", panda: "black and white cartoon reaction", photo: "photographic", sticker: "cartoon sticker" };
      const localStyles = { "3d": "sticker", anime: "comic", panda: "comic", photo: "poster", sticker: "sticker" };
      const cases = showcase?.cases?.filter(example => findItem(example.ref)) || [];
      const gallery = cases.length === 4 ? cases : [];
      const examples = new Map(gallery.map(example => [example.ref, example]));
      const inspiration = (showcase?.ideas || []).filter(idea => findItem(idea.template_id));
      const ideaById = new Map(inspiration.map(idea => [idea.template_id, idea]));
      const presetRow = (id, example) => [id, example.caption, example.caption, example.action, example.action, localStyles[example.style] || "sticker"];
      const formPresets = gallery.length ? gallery.map(example => presetRow(example.ref, example)) : samples;
      const requestedExample = gallery.find(example => example.key === params.get("example") && example.ref === requested);
      const sample = formPresets
        .slice(0, 4)
        .map(([id]) => {
          const reference = findItem(id), example = examples.get(id);
          return example ? { ...reference, id, src: example.reference.src, title: example.name, title_en: example.name } : reference;
        })
        .filter(Boolean);
      if (findItem(selected) && !sample.some((i) => findItem(i.id) === findItem(selected)))
        sample.unshift(findItem(selected));
      const ai = !!me.capabilities?.ai;
      w.innerHTML =
        heading(
          t("一句话，做出同款表情包", "Make a reaction from a single sentence"),
          t(
            "选参考图、写配文，做一张有自己表情的梗图。",
            "Choose a reference and add a caption to make a reaction of your own.",
          ),
        ) +
        '<div class="wb-studio"><form class="wb-toolform wb-panel"><h2>' +
        t("制作表情", "Create a sticker") +
        "</h2><fieldset><legend>" +
        t("制作方式", "Creation mode") +
        '</legend><div class="wb-switch wb-mode">' +
        '<button type="button" data-mode="local" aria-pressed="true">' +
        t("模板合成", "Template") +
        '</button><button type="button" data-mode="ai" aria-pressed="false" ' +
        (!ai ? "disabled" : "") +
        ">" +
        t("AI 生图", "AI generation") +
        "</button></div><small data-mode-hint></small></fieldset>" +
        "<fieldset><legend>" +
        t("参考图", "Reference") +
        '</legend><div class="wb-references" data-refs></div><label class="wb-upload">' +
        icon("＋") +
        "<span data-upload-name>" +
        t("上传自己的参考图", "Upload a reference") +
        '</span><input type="file" accept="image/png,image/jpeg,image/gif,image/webp" name="file"></label><small>' +
        t(
          "PNG、JPG、GIF、WebP · 最大 4 MB · 最长边 4096 px",
          "PNG, JPG, GIF or WebP · up to 4 MB · longest edge 4096 px",
        ) +
        '</small><div class="studio-reference-tools"><button class="wb-secondary" type="button" data-caption-editor>' +
        t("自由加字", "Caption editor") + '</button><button type="button" class="wb-quiet" data-clear-ref></button></div></fieldset>' +
        field(
          t("画面风格", "Style"),
          '<select name="style">' +
            [
              ["sticker", t("贴纸", "Sticker")],
              ["comic", t("漫画", "Comic")],
              ["poster", t("海报", "Poster")],
            ]
              .map(([a, b]) => selectOpt(a, b, prior.style || "sticker"))
              .join("") +
            "</select>",
        ) +
        "<div data-scene>" +
        field(
          t("画面描述", "Scene description"),
          '<textarea name="description" maxlength="4000" rows="2" placeholder="' +
            t(
              "例如，一只刚下班的猫举起双手",
              "A cat throwing its paws up after work",
            ) +
            '">' +
            escape(prior.description ?? requestedExample?.action ?? "") +
            "</textarea>",
        ) +
        "</div>" +
        field(
          t("配文", "Caption"),
          '<input name="caption" maxlength="30" value="' +
            escape(
              prior.caption ?? requestedExample?.caption ??
                (requested && findItem(selected)
                  ? label(findItem(selected))
                  : ""),
            ) +
            '" placeholder="' +
            t("例如，下班啦！", "Finally off the clock!") +
            '">',
        ) +
        info +
        '<div class="wb-action-row"><button class="wb-primary" type="submit" data-submit></button>' +
        accountLine() +
        '</div><div class="studio-generation-progress" hidden><div class="studio-progress-heading"><span data-progress-label></span><span class="studio-progress-percent" aria-hidden="true">0%</span></div>' +
        '<div class="studio-progress-track" role="progressbar" aria-label="' + t("制作器成品进度", "Image creation progress") +
        '" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><span class="studio-progress-fill"></span></div></div>' +
        '<div class="studio-credit-warning" data-credit-warning hidden></div></form>' +
        '<section class="wb-preview wb-panel"><div class="wb-panel-head"><h2>' +
        t("预览", "Preview") +
        '</h2><span data-preview-type></span></div><div class="studio-result-frame"><div class="wb-stage" data-preview></div>' +
        '<div class="studio-result-notice" hidden><span data-result-message role="status"></span><span class="studio-progress-percent" data-preview-percent aria-hidden="true" hidden></span>' +
        '<span class="studio-progress-track studio-progress-mirror" aria-hidden="true" hidden><span class="studio-progress-fill"></span></span><button type="button" class="wb-secondary" data-retry-preview hidden>' +
        t("重新加载成品", "Reload preview") +
        '</button></div></div><div data-result-actions></div></section></div>';
      const form = $("form"),
        cap = form.elements.caption,
        desc = form.elements.description,
        style = form.elements.style;
      const modeField = form.querySelector("fieldset");
      const modeDetails = document.createElement("details");
      modeDetails.className = "studio-mode";
      modeDetails.innerHTML =
        "<summary>" + t("制作方式", "Creation mode") + "</summary>";
      form.querySelector(".wb-action-row").before(modeDetails);
      modeDetails.append(modeField);
      const refs = $("[data-refs]");
      const tiles = document.createElement("div");
      tiles.className = "studio-ref-row";
      refs.before(tiles);
      tiles.append($(".wb-upload"), refs);
      const chips = document.createElement("div");
      chips.className = "studio-style-options";
      chips.setAttribute("role", "group");
      chips.setAttribute("aria-label", t("画面风格", "Style"));
      const styleLabel = style.closest("label");
      styleLabel.after(chips);
      styleLabel.classList.add("studio-style-label");
      let mode = ai && prior.mode !== "local" ? "ai" : "local";
      const styles = {
        local: [
          ["sticker", t("贴纸", "Sticker")],
          ["comic", t("漫画", "Comic")],
          ["poster", t("海报", "Poster")],
        ],
        ai: [
          ["automatic", t("自动", "Automatic")],
          [
            "black and white cartoon reaction",
            t("黑白梗图", "Monochrome meme"),
          ],
          ["photographic", t("真实照片", "Photo")],
          ["cartoon sticker", t("卡通贴纸", "Cartoon sticker")],
          ["3D character", t("3D 角色", "3D character")],
          ["anime illustration", t("二次元", "Anime")],
        ],
      };
      const styleByMode = {local: localStyles[requestedExample?.style] || "sticker", ai: aiStyles[requestedExample?.style] || "automatic"};
      if (styles[mode].some(([key]) => key === prior.style))
        styleByMode[mode] = prior.style;
      const counters = [cap, desc].map((input) => {
        const el = document.createElement("small");
        el.className = "wb-counter";
        input.after(el);
        return { input, el };
      });
      function countInput() {
        for (const { input, el } of counters)
          el.textContent = input.value.length + " / " + input.maxLength;
      }
      function remember() {
        styleByMode[mode] = style.value;
        countInput();
        drafts.set("generate", {
          ref: requested,
          selected,
          uploaded,
          uploadName,
          style: style.value,
          caption: cap.value,
          description: desc.value,
          mode,
        });
      }
      const stage = $("[data-preview]");
      const actions = $("[data-result-actions]");
      const resultNotice = $(".studio-result-notice");
      const reloadPreview = $("[data-retry-preview]");
      const progress = $(".studio-generation-progress");
      const track = progress.querySelector('[role="progressbar"]');
      const resultMessage = $("[data-result-message]");
      const mirrorPercent = $("[data-preview-percent]");
      const mirrorTrack = $(".studio-progress-mirror");
      const savedMessage = t("成品已保存", "Image saved");
      const loadingMessage = t("正在加载成品…", "Loading your image…");
      const generationStages = {
        preparing: [25, t("正在准备素材…", "Preparing your materials…")],
        rendering: [40, t("正在生成画面…", "Generating your image…")],
        saving: [60, t("正在保存成品…", "Saving your image…")],
        ready: [75, savedMessage],
      };
      let percentage = 0;
      let previewVersion = 0;
      function restartProgress(value, message) {
        percentage = value;
        w.classList.add("studio-progress-reset");
        setProgress(value, message);
        // Start the next fill at its own baseline, even after a completed image.
        track.getBoundingClientRect();
        w.classList.remove("studio-progress-reset");
      }
      function setProgress(value, message) {
        if (value < percentage) return;
        percentage = value;
        const percent = value + "%";
        progress.hidden = false;
        w.style.setProperty("--studio-progress", String(value / 100));
        track.setAttribute("aria-valuenow", String(value));
        track.setAttribute("aria-valuetext", message + " " + percent);
        progress.querySelector("[data-progress-label]").textContent = t("制作进度 · ", "Creation progress · ") + message;
        progress.querySelector(".studio-progress-percent").textContent = percent;
        mirrorPercent.textContent = percent;
        if (!resultNotice.hidden && resultMessage.textContent !== message) resultMessage.textContent = message;
      }
      function previewStatus(message = "", retryImage = null, retrying = false) {
        resultNotice.hidden = !message;
        resultMessage.textContent = message;
        mirrorPercent.hidden = mirrorTrack.hidden = !message || Boolean(retryImage);
        reloadPreview.hidden = !retryImage && !retrying;
        reloadPreview.setAttribute("aria-disabled", String(retrying));
        reloadPreview.onclick = retryImage;
        stage.setAttribute("aria-busy", String(Boolean(message && !retryImage)));
        actions.classList.toggle("studio-actions-pending", Boolean(message));
      }
      function refreshPreview(decodedImage) {
        ++previewVersion;
        previewStatus();
        if (!decodedImage) progress.hidden = true;
        const item = built || findItem(selected);
        const img = built?.src || uploaded || examples.get(selected)?.reference.src || item?.src;
        stage.dataset.style =
          mode === "local" && !built ? style.value : "";
        $("[data-preview-type]").textContent = built
          ? t("已生成 · 100%", "Generated · 100%")
          : t("构图参考", "Reference layout");
        if (decodedImage) {
          const proof = document.createElement("div");
          proof.className = "wb-proof studio-result-ready";
          proof.append(decodedImage);
          stage.replaceChildren(proof);
        } else stage.innerHTML = img
          ? '<div class="wb-proof"><img src="' +
            src(img) +
            '" alt="' +
            escape(item ? label(item) : t("参考图", "Reference image")) +
            '">' +
            (!built && cap.value ? "<b>" + escape(cap.value) + "</b>" : "") +
            "</div>"
          : state(
              mode === "local"
                ? t("自动匹配参考图", "Automatic reference")
                : t("从描述开始", "Start with a description"),
              mode === "local"
                ? t(
                    "合成时按配文从图库选图，也可以手动选择。",
                    "Your caption will be matched to a reference from the library.",
                  )
                : t(
                    "根据你的描述直接生成，也可以添加参考图。",
                    "Generate from your scene description, or choose a reference.",
                  ),
            );
        actions.innerHTML = built
          ? '<div class="wb-button-row"><a class="wb-primary" download href="' +
            escape(siteUrl(`/api/v1/memes/${encodeURIComponent(built.id)}/download`)) +
            '">' +
            t("下载", "Download") +
            "</a>" +
            go(
              "/meme/" + encodeURIComponent(built.id),
              t("查看", "View"),
              "wb-secondary",
            ) +
            '<button type="button" class="wb-secondary" data-edit-result>' +
            t("给成品加字", "Caption this result") +
            '</button><button type="button" class="wb-secondary" data-regenerate ' +
            (insufficient() || busy ? "disabled" : "") +
            ">" +
            t("再来一张", "Generate another") +
            "</button></div>"
          : "";
        if (built) {
          actions.querySelector("[data-edit-result]").onclick = event =>
            editCaption(event.currentTarget, built);
          actions.querySelector("[data-regenerate]").onclick = () => {
            if (!busy && !insufficient()) form.requestSubmit();
          };
        }
      }
      async function showGeneratedImage(item, retrying = false) {
        const version = ++previewVersion;
        const current = () => active() && version === previewVersion;
        previewStatus(loadingMessage, null, retrying);
        if (retrying) restartProgress(75, loadingMessage);
        else setProgress(75, loadingMessage);
        const image = new Image();
        image.alt = label(item);
        let blobUrl;
        try {
          const blob = await downloadPreview(siteUrl(item.src), fraction => {
            if (current()) setProgress(75 + Math.floor(20 * fraction), loadingMessage);
          });
          if (!current()) return;
          setProgress(95, t("正在显示成品…", "Preparing the preview…"));
          image.src = blobUrl = URL.createObjectURL(blob);
          await image.decode();
        } catch {
          if (blobUrl) URL.revokeObjectURL(blobUrl);
          if (current()) {
            const message = t("作品已保存，暂时无法加载预览。", "Your image was saved, but the preview could not load.");
            setProgress(percentage, message);
            previewStatus(message, () => showGeneratedImage(item, true));
          }
          return;
        }
        if (!current()) {
          URL.revokeObjectURL(blobUrl);
          return;
        }
        const focusDownload = retrying && document.activeElement === reloadPreview;
        built = item;
        refreshPreview(image);
        setProgress(100, t("成品已就绪", "Image ready"));
        // Keep the full image available for the browser's native image actions.
        const release = new MutationObserver(() => {
          if (image.isConnected) return;
          URL.revokeObjectURL(blobUrl);
          release.disconnect();
        });
        release.observe(stage, { childList: true });
        release.observe(root.parentElement, { childList: true });
        if (focusDownload) actions.querySelector("a[download]").focus({preventScroll: true});
      }
      async function editCaption(button, result) {
        if (button.disabled || busy) return;
        button.disabled = true;
        try {
          let source = result;
          if (!source && uploaded) source = { src: uploaded, title: uploadName };
          if (!source) {
            const fallback = sample[0] || presets[0];
            const ref = findItem(selected) || fallback;
            if (!ref) throw Error(t("请先上传参考图。", "Upload a reference first."));
            source = await api("/api/v1/memes/" + encodeURIComponent(ref.id));
            if (!source?.src) throw Error(t("原图暂未就绪，请选择其他参考图。", "This image is not ready. Choose another reference."));
            if (!selected && active()) {
              selected = ref.id;
              remember();
              controls();
            }
          }
          const { openCaptionEditor } = await import("./caption-editor.js");
          if (active()) {
            feedback();
            await openCaptionEditor({ host: w, t, source: { ...source, title: label(source) }, caption: result ? "" : cap.value });
          }
        } catch (error) {
          feedback(error);
        } finally {
          button.disabled = false;
        }
      }
      function creditControls() {
        const short = insufficient();
        const box = $("[data-credit-warning]");
        box.hidden = !short;
        box.innerHTML = short
          ? "<p>" +
            t("额度不够了。每张 ", "More credits needed. Each image costs ") +
            size(generationCost) +
            t(" 额度，你还剩 ", " credits. Your balance is ") +
            size(creditBalance) +
            "。</p>" +
            go("/pricing", me.capabilities?.payments ? t("查看套餐", "View plans") : t("查看免费权益", "Free benefits"), "wb-secondary")
          : "";
        $(".wb-action-row").hidden = short;
        const balance = $(".wb-action-row > span strong");
        if (balance) balance.textContent = size(creditBalance);
      }
      function controls() {
        countInput();
        style.innerHTML = styles[mode]
          .map(([id, n]) => selectOpt(id, n, styleByMode[mode]))
          .join("");
        chips.innerHTML = styles[mode]
          .map(
            ([id, name]) =>
              '<button type="button" data-style-option="' +
              escape(id) +
              '" aria-pressed="' +
              (style.value === id) +
              '">' +
              escape(name) +
              "</button>",
          )
          .join("");
        chips.querySelectorAll("button").forEach(
          (b) =>
            (b.onclick = () => {
              if (busy) return;
              styleByMode[mode] = b.dataset.styleOption;
              built = null;
              controls();
              remember();
            }),
        );
        $("[data-scene]").hidden = false;
        cap.required = false;
        $("[data-refs]").innerHTML = sample
          .map(
            (a) =>
              '<button type="button" class="wb-ref" aria-label="' +
              escape(label(a)) +
              '" title="' +
              escape(label(a)) +
              '" aria-pressed="' +
              (!uploaded && findItem(selected) === findItem(a.id)) +
              '" data-ref="' +
              escape(a.id) +
              '"><img src="' +
              src(a.src) +
              '" alt=""><span>' +
              escape(label(a)) +
              "</span></button>",
          )
          .join("");
        all("[data-ref]").forEach(
          (b) =>
            (b.onclick = () => {
              if (busy) return;
              selected = b.dataset.ref;
              uploaded = "";
              uploadName = "";
              form.elements.file.value = "";
              built = null;
              controls();
              remember();
            }),
        );
        $("[data-clear-ref]").textContent =
          mode === "ai"
            ? t(
                "清除参考图，按描述生成",
                "Clear reference · generate from text",
              )
            : t("按配文自动选图", "Auto-select from caption");
        $("[data-clear-ref]").setAttribute(
          "aria-pressed",
          String(!selected && !uploaded),
        );
        $("[data-upload-name]").textContent =
          uploadName || t("上传参考图", "Upload image");
        all("[data-mode]").forEach((b) =>
          b.setAttribute("aria-pressed", b.dataset.mode === mode),
        );
        $("[data-mode-hint]").textContent =
          mode === "ai"
            ? t("使用已连接的图像模型。", "Uses the connected image model.")
            : ai
              ? t(
                  "将参考图和配文合成为一张图。",
                  "Combine your reference and caption into an image.",
                )
              : t(
                  "模板合成可用。连接图像模型后可使用 AI 生图。",
                  "Template composition is ready. Connect an image model to enable AI generation.",
                );
        $("[data-submit]").textContent = user
          ? mode === "ai"
            ? t("AI 生成 · ", "Generate · ") +
              size(me.generation_cost || 500) +
              t(" 额度", " credits")
            : t("合成表情 · 免费", "Create sticker · Free")
          : t("免费注册并生成", "Sign up to generate");
        creditControls();
        refreshPreview();
      }
      $("[data-caption-editor]").onclick = event => editCaption(event.currentTarget);
      $("[data-clear-ref]").onclick = () => {
        if (busy) return;
        selected = "";
        uploaded = "";
        uploadName = "";
        form.elements.file.value = "";
        built = null;
        remember();
        controls();
      };
      all("[data-mode]").forEach(
        (b) =>
          (b.onclick = () => {
            if (busy) return;
            mode = b.dataset.mode;
            built = null;
            controls();
            remember();
          }),
      );
      form.elements.file.onchange = async (e) => {
        const file = e.target.files[0];
        if (!file) return;
        try {
          if (
            file.size > 4 * 1024 * 1024 ||
            !["image/png", "image/jpeg", "image/gif", "image/webp"].includes(
              file.type,
            )
          )
            throw Error(
              t(
                "请选择 4 MB 以内的 PNG、JPG 或 WebP。",
                "Choose a PNG, JPG, GIF or WebP under 4 MB.",
              ),
            );
          const data = await readImage(file);
          const probe = new Image();
          probe.src = data;
          await probe.decode();
          if (Math.max(probe.naturalWidth, probe.naturalHeight) > 4096)
            throw Error(
              t(
                "图片最长边请控制在 4096 像素内。",
                "The longest edge must be 4096 px or less.",
              ),
            );
          if (!active() || busy) return;
          uploaded = data;
          uploadName = file.name;
          selected = "";
          built = null;
          controls();
          remember();
          feedback();
        } catch (e) {
          feedback(e);
        }
      };
      form.oninput = (e) => {
        if (e.target.type !== "file") {
          remember();
          built = null;
          refreshPreview();
        }
      };
      form.onsubmit = async (e) => {
        e.preventDefault();
        if (busy || insufficient()) return;
        remember();
        if (!user) {
          navigate("/login?mode=signup&next=" + encodeURIComponent(ret));
          return;
        }
        if (!cap.value.trim() && !desc.value.trim()) {
          feedback(
            t(
              "请填写配文或 AI 画面描述。",
              "Enter a caption or an AI scene description.",
            ),
          );
          return;
        }
        const b = $("[data-submit]");
        busy = true;
        ++previewVersion;
        const starting = t("正在准备请求…", "Preparing your request…");
        previewStatus(starting);
        restartProgress(0, starting);
        let stopWatching;
        pending(b, true);
        feedback();
        form
          .querySelectorAll("input,select,textarea,button")
          .forEach((el) => (el.disabled = true));
        try {
          const r = await submitWork("/api/v1/generate", {
            caption: cap.value.trim(),
            description: desc.value.trim(),
            style: style.value,
            mode,
            ...(uploaded
              ? { image: uploaded }
              : selected && !(mode === "ai" && ideaById.has(selected))
                ? { reference_id: selected }
                : {}),
          }, requestId => {
            setProgress(20, t("正在生成…", "Generating…"));
            stopWatching = watchGeneration(api, requestId, active, stage => {
              if (generationStages[stage]) setProgress(...generationStages[stage]);
            });
          });
          stopWatching?.();
          if (!active()) return;
          creditBalance = Number(r.credits);
          creditControls();
          drafts.delete("generate");
          await showGeneratedImage(r.item);
        } catch (e) {
          if (active()) {
            feedback(e);
            refreshPreview();
            setProgress(percentage, t("本次生成未完成", "Generation did not complete"));
          }
          return;
        } finally {
          stopWatching?.();
          if (active()) {
            busy = false;
            form
              .querySelectorAll("input,select,textarea,button")
              .forEach((el) => (el.disabled = el.dataset.mode === "ai" && !ai));
            pending(b, false);
            creditControls();
            const again = actions.querySelector("[data-regenerate]");
            if (again) again.disabled = insufficient();
          }
        }
        if (active()) {
          notify(t("作品已存入私人图库", "Saved to your library"));
          await refreshUser().catch(error => { if (active()) feedback(error); });
        }
      };
      const availableExamples = formPresets.filter(([id]) => findItem(id));
      const ideaRows = inspiration.length ? inspiration.map(idea => presetRow(idea.template_id, idea)) : availableExamples;
      function loadPreset(row) {
        if (!row || busy) return;
        selected = row[0];
        uploaded = "";
        uploadName = "";
        form.elements.file.value = "";
        built = null;
        cap.value = t(row[1], row[2]);
        desc.value = t(row[3], row[4]);
        const sourceExample = examples.get(row[0]) || ideaById.get(row[0]);
        styleByMode[mode] = mode === "ai" ? aiStyles[sourceExample?.style] || "cartoon sticker" : row[5];
        controls();
        remember();
        form.scrollIntoView({ behavior: "smooth", block: "start" });
        cap.focus({ preventScroll: true });
      }
      if (availableExamples.length) {
        const tour = document.createElement("section");
        tour.className = "wb-character-tour wb-panel";
        const intro = document.createElement("div");
        intro.className = "studio-intro";
        const head = $(".wb-heading");
        head.before(intro);
        intro.append(head, tour);
        head.insertAdjacentHTML(
          "beforeend",
          '<div class="studio-feature-badges"><span>' +
            t("参考图做同款", "Remix a reference") +
            "</span><span>" +
            t("中英文配文", "Bilingual captions") +
            "</span><span>" +
            t("多种画风", "Multiple styles") +
            "</span></div>",
        );
        function showPreset(i) {
          const row = availableExamples[i],
            art = findItem(row[0]);
          const pairTile = (caption, isResult) =>
            '<figure><div><img src="' +
            src(art.src) +
            '" alt="' +
            escape(label(art)) +
            '">' +
            (isResult ? "<b>" + escape(t(row[1], row[2])) + "</b>" : "") +
            "</div><figcaption>" +
            caption +
            "</figcaption></figure>";
          tour.innerHTML =
            '<div class="studio-example-top">' +
            pairTile(t("参考图", "Reference"), false) +
            '<span aria-hidden="true">→</span>' +
            pairTile(t("同款示例", "Variation"), true) +
            '<p class="studio-tour-prompt" title="' +
            escape(t(row[3], row[4])) +
            '"><span>' +
            t("参考图 + 一句配文", "Reference + caption") +
            "</span><strong>" +
            escape(t(row[1], row[2])) +
            "</strong></p></div>" +
            '<div class="studio-example-bottom"><div class="studio-example-picker">' +
            availableExamples
              .slice(0, 4)
              .map((x, n) => {
                const item = findItem(x[0]);
                return (
                  '<button type="button" data-tour="' +
                  n +
                  '" aria-label="' +
                  escape(label(item)) +
                  '" aria-pressed="' +
                  (n === i) +
                  '"><img src="' +
                  src(item.src) +
                  '" alt=""></button>'
                );
              })
              .join("") +
            '</div><button type="button" class="wb-secondary" data-apply-tour>' +
            t("用这个做同款", "Remix this example") +
            "</button></div>";
          tour
            .querySelectorAll("[data-tour]")
            .forEach(
              (b) => (b.onclick = () => showPreset(Number(b.dataset.tour))),
            );
          tour.querySelector("[data-apply-tour]").onclick = () =>
            loadPreset(row);
        }
        if (gallery.length) {
          showExamplePairs(tour, gallery, {
            t, escape, initial: Math.max(0, gallery.indexOf(requestedExample)),
            apply: example => loadPreset(presetRow(example.ref, example)),
          });
        } else {
          showPreset(0);
        }
        const strip = document.createElement("section");
        strip.className = "wb-inspiration";
        strip.innerHTML =
          "<h2>" +
          t("没灵感？点一张做同款", "Need inspiration? Remix a reaction") +
          "</h2><div>" +
          ideaRows
            .map(
              (r, i) =>
                '<button type="button" data-idea="' +
                i +
                '"><img loading="lazy" src="' +
                src(ideaById.get(r[0])?.media.src || findItem(r[0]).src) +
                '" alt=""><strong>' +
                escape(t(r[1], r[2])) +
                "</strong></button>",
            )
            .join("") +
          "</div>";
        w.append(strip);
        if (requestedExample) requestAnimationFrame(() => form.scrollIntoView({ block: "start" }));
        strip
          .querySelectorAll("[data-idea]")
          .forEach(
            (b) =>
              (b.onclick = () =>
                loadPreset(ideaRows[Number(b.dataset.idea)])),
          );
      }
      w.insertAdjacentHTML(
        "beforeend",
        faq([
          [
            t("怎么制作同款表情？", "How do I remix a reaction?"),
            t(
              "选择角色或上传参考图，填写画面和配文，再点击生成。",
              "Choose a character or upload a reference, enter your scene and caption, then generate.",
            ),
          ],
          [
            t("怎样下载成品？", "How do I download the result?"),
            t(
              "作品完成后可从预览区下载，之后也可在私人图库中重新打开。",
              "Download directly from the result preview or reopen your saved work in your library.",
            ),
          ],
          [
            t("可以用自己的图吗？", "Can I use my own image?"),
            t(
              "支持 PNG、JPEG、GIF 和 WebP。动图取首帧作为参考，请选择有权使用的图片。",
              "Upload PNG, JPEG, GIF, or WebP images that you have permission to use. Animated references use their first frame.",
            ),
          ],
          [
            t("模板合成和 AI 生图怎么收费？", "How much does it cost?"),
            t(
              "模板合成免费。连接模型后，AI 每成功生成一张图扣 500 额度，失败会退回预留额度。",
              "Template composition is free. With a connected model, each successful AI image costs 500 credits; failed jobs release their reservation.",
            ),
          ],
          [
            t("作品会公开展示吗？", "Who can view my work?"),
            t(
              "作品保存在你的私人图库。可以下载文件，也能从详情页继续做同款。",
              "Your work is saved to your private library. Download it or remix it again from its detail page.",
            ),
          ],
          [
            t("生成后能否商用？", "Can I use the result commercially?"),
            t(
              "请核对参考图和角色的具体许可。生成或合成操作不会扩大原素材的授权范围。",
              "Check the license for the reference and character. Creating a variation does not extend the source license.",
            ),
          ],
        ]),
      );
      controls();
      return;
    }
    if (page === "match") {
      if (!user) {
        const showcase = await readShowcase(lang);
        if (active()) renderMatchIntro(showcase?.match);
        return;
      }
      setLoading();
      const [me, folders] = await Promise.all([api("/api/me"), api("/api/folders")]);
      if (!active()) return;
      if (!me.user || me.user.id !== user.id) {
        await refreshUser();
        if (active()) navigate("/match", true);
        return;
      }
      const saved = articleDraft(user.id);
      const linkedFolder = params.get("folder");
      const recordId = params.get("record") || (!linkedFolder || linkedFolder === saved.folder_id ? saved.recordId : null);
      const recordPath = id => "/api/matches/" + encodeURIComponent(id);
      let record = null, restoreError;
      if (recordId) {
        try { record = await api(recordPath(recordId)); }
        catch (error) { restoreError = error; }
        if (!active()) return;
      }
      const initial = restoreError?.status === 404 ? {} :
        recordId && recordId !== saved.recordId ? record || {} : saved;
      const selectedFolder = linkedFolder || initial.folder_id || "";
      const folderOptions = [selectOpt("", t("全部公共图片", "All public images"), selectedFolder),
        ...folders.items.map(f => selectOpt(f.id, f.name + " (" + f.count + ")", selectedFolder))];
      if (selectedFolder && !folders.items.some(f => f.id === selectedFolder))
        folderOptions.push(selectOpt(selectedFolder, t("原素材夹已删除", "Previous folder deleted"), selectedFolder));
      let quota = me.capabilities?.ai_match ? me.article_match_quota : null;
      let balance = me.user.credits, lastCount, submitting = false, editing = false;
      const submitLabel = t("开始配图", "Illustrate article");
      const loadingLabel = t("正在阅读文章…", "Reading your article…");
      const emptyState = state(t("配好图的文章会出现在这里", "Your illustrated article will appear here"),
        t("粘贴文章，选好数量后开始配图。也可以先填入示例看看效果。", "Paste your draft, choose an image count and start. You can also try the example."));
      const balanceLine = (balance, count) => (count === undefined ? "" : t("本次扣 ", "Used ") + size(count * 20) + t(" 额度 · ", " credits · ")) +
        t("剩余 ", "Balance ") + "<b data-match-balance>" + size(balance) + "</b>" + t(" 额度", " credits") +
        (count === undefined ? t(" · 每插入一张图使用 20 额度", " · 20 credits per image placed") : "");
      w.innerHTML = heading(matchTitle(), matchDescription()) +
        `<div class="wb-studio"><form class="wb-toolform wb-live-form"><div class="wb-editor">
        <div class="wb-panel-head"><h2>${t("你的文章", "Your article")}</h2><div class="match-actions">${go("/library?tab=matches", t("最近配图", "Recent articles"), "wb-quiet")}<button class="wb-quiet" data-example type="button">${t("填入示例文章", "Use example article")}</button><button class="wb-quiet" data-undo-example type="button" hidden>${t("撤销示例替换", "Undo example")}</button></div></div>
        <label class="wb-field"><span class="wb-sr">${t("文章内容", "Article text")}</span><textarea name="article" maxlength="24000" required aria-describedby="match-paragraphs" placeholder="${t("在这里粘贴文章，支持纯文本和 Markdown…", "Paste an article here as text or Markdown…")}"></textarea></label></div>
        <small id="match-paragraphs" role="status"></small>
        <div class="wb-folder-source"><label>${t("配图素材范围", "Image source")} <select name="folder_id">${folderOptions.join("")}</select></label>
        ${go("/library?tab=folders", t("管理素材夹", "Manage folders"), "wb-quiet")}<small role="status" data-folder-hint></small></div>
        <div class="match-controls"><label>${t("配图数量", "Images")} <select name="count"></select></label>
        <label><input type="checkbox" name="commercial" ${initial.commercial ? "checked" : ""}> ${t("只用可商用的图", "Commercially licensed only")}</label>
        <button class="wb-primary" type="submit"><span aria-hidden="true">✦</span> <span data-match-submit>${submitLabel}</span></button></div>
        <div><small data-match-cost role="status"></small> <button type="button" class="wb-quiet" data-refresh-quota hidden>${t("刷新次数", "Refresh allowance")}</button></div>
        ${me.capabilities?.ai_match ? '<small>' + t("开始配图后，文本模型会读取文章，从本站图库选图。","When you start, the text model reads your article and selects images from this library.") + '</small>' : ''}${info}</form>
        <section class="wb-preview wb-match-result" aria-label="${t("配图结果","Matching results")}"><div data-match-output>${emptyState}</div></section></div>
        <dialog class="match-version-dialog" aria-labelledby="match-version-title" aria-describedby="match-version-detail">
          <h2 id="match-version-title">${t("导出上次的成稿？", "Export the previous version?")}</h2><p id="match-version-detail"></p>
          <div class="match-actions"><button type="button" class="wb-quiet" data-cancel-export autofocus>${t("取消导出", "Cancel export")}</button>
          <button type="button" class="wb-primary" data-confirm-export>${t("导出上次成稿", "Export previous version")}</button></div>
        </dialog>
        ${matchSteps()}${matchFAQ()}<p class="match-engine">${me.capabilities?.ai_match ? t("配图引擎 · AI 选图","Matching engine · AI") : t("配图引擎 · 本地图库匹配","Matching engine · Local catalog")}</p>`;
      const form = $("form"),
        article = form.elements.article,
        submit = form.querySelector("[type=submit]"),
        submitText = $("[data-match-submit]"),
        refreshButton = $("[data-refresh-quota]"),
        cost = $("[data-match-cost]"),
        output = $("[data-match-output]");
      article.value = initial.article || "";
      let preferredCount = Number(initial.count) || 4, eligible = 0;
      let exampleUndo = typeof initial.exampleUndo?.original === "string" && typeof initial.exampleUndo?.sample === "string"
        ? initial.exampleUndo : null;
      function countParagraphs() {
        eligible = matchableLines(article.value);
        const maximum = Math.max(1, Math.min(8, eligible || 8));
        const current = String(Math.min(maximum, preferredCount));
        form.elements.count.innerHTML = Array.from({length: maximum}, (_, i) =>
          selectOpt(String(i + 1), String(i + 1), current)).join("");
        $("#match-paragraphs").textContent = eligible
          ? t(`识别到 ${eligible} 个可配图段落，本次最多可配 ${maximum} 张。`, `${eligible} eligible paragraphs. Choose up to ${maximum} images.`)
          : t("每段正文可配一张图。请填写至少 3 个字符的正文，段落之间用换行分开。", "Each paragraph can take one image. Enter at least 3 characters of body text and use line breaks between paragraphs.");
        showAllowance();
      }
      function showAllowance() {
        const exhausted = quota?.remaining === 0;
        const folderId = form.elements.folder_id.value;
        const folder = folders.items.find(f => f.id === folderId);
        const folderEmpty = Boolean(folderId && !(form.elements.commercial.checked ? folder?.commercial_count : folder?.count));
        $("[data-folder-hint]").textContent = folderEmpty ? t("该范围内没有可用图片，请调整选择或添加收藏。", "No eligible images. Change the selection or add favorites to this folder.") : "";
        submit.disabled = submitting || editing || exhausted || !eligible || folderEmpty;
        submitText.textContent = submitting ? loadingLabel : exhausted ? t("今日次数已用完", "Daily limit reached") : submitLabel;
        refreshButton.hidden = !exhausted;
        if (quota) {
          cost.textContent = t(
            `今日 AI 配图剩余 ${quota.remaining} / ${quota.limit} 次 · 免费 · 北京时间 00:00 恢复`,
            `Free AI matches left today: ${quota.remaining} / ${quota.limit}. Resets at midnight Beijing time (UTC+8).`,
          );
        } else {
          cost.innerHTML = balanceLine(balance, lastCount);
        }
      }
      function scheduleReset() {
        clearTimeout(matchResetTimer);
        if (!quota) return;
        const untilReset = Date.parse(quota.resets_at) - Date.now();
        if (Number.isFinite(untilReset))
          matchResetTimer = setTimeout(refreshAllowance, Math.max(1000, untilReset + 1000));
      }
      async function refreshAllowance() {
        if (!active()) return;
        refreshButton.disabled = true;
        try {
          const current = await api("/api/me");
          if (!active()) return;
          quota = current.capabilities?.ai_match ? current.article_match_quota : null;
          balance = current.user?.credits;
          showAllowance();
          scheduleReset();
        } catch {
          if (active() && quota) {
            clearTimeout(matchResetTimer);
            matchResetTimer = setTimeout(refreshAllowance, 60000);
          }
        } finally {
          refreshButton.disabled = false;
        }
      }
      refreshButton.onclick = refreshAllowance;
      countParagraphs();
      scheduleReset();
      function remember() {
        storeArticleDraft({
          uid: user.id, recordId: record?.id || null, exampleUndo,
          article: article.value, count: preferredCount, commercial: form.elements.commercial.checked, folder_id: form.elements.folder_id.value,
        });
      }
      form.oninput = event => {
        if (event.target === article) countParagraphs();
        if (event.target === form.elements.count) preferredCount = Number(form.elements.count.value);
        if (event.target === form.elements.folder_id) {
          const url = new URL(location.href);
          url.searchParams.delete("folder");
          history.replaceState(history.state, "", url);
        }
        if (event.target === form.elements.folder_id || event.target === form.elements.commercial) showAllowance();
        syncRecordVersion();
        remember();
      };
      const exampleButton = $("[data-example]"), undoExampleButton = $("[data-undo-example]");
      function updateExampleButtons() {
        exampleButton.hidden = Boolean(exampleUndo);
        undoExampleButton.hidden = !exampleUndo;
      }
      function replaceArticle(text) {
        article.value = text;
        article.dispatchEvent(new Event("input", {bubbles: true}));
        updateExampleButtons();
        article.focus();
      }
      updateExampleButtons();
      exampleButton.onclick = () => {
        const sample = t(
          "周一早上，闹钟响了三遍，我还在和被子谈判。\n\n到了公司，老板说今天提早下班，我瞬间满血复活。\n\n下午需求又改了，屏幕前的我只剩一脸无语。\n\n终于下班，我只想对认真工作的自己说一声：辛苦了。",
          "On Monday morning, I negotiated with my alarm for a full ten minutes.\n\nThe boss announced an early finish and my energy came right back.\n\nThen the requirements changed. I stared at the screen in disbelief.\n\nFinally home, I gave myself a well-deserved pat on the back.",
        );
        if (article.value === sample || exampleUndo) return;
        exampleUndo = {original: article.value, sample};
        replaceArticle(sample);
        notify(t("已填入示例，可撤销替换。", "Example inserted. You can undo this change."));
      };
      undoExampleButton.onclick = () => {
        if (!exampleUndo) return;
        const {original, sample} = exampleUndo;
        if (article.value !== sample && article.value !== original &&
            !confirm(t("恢复替换前的正文会覆盖你刚编辑的文字。继续恢复？", "Restoring your original draft will replace your latest edits. Continue?"))) return;
        exampleUndo = null;
        replaceArticle(original);
        notify(t("已撤销示例替换。", "Example replacement undone."));
      };
      function placementPreview(p) {
        const image = p.image, title = label(image);
        const mood = p.mood || (lang === "en" ? image.tags_en : image.tags)?.[0] || title;
        const path = (lang === "zh" ? "/zh" : "") + "/meme/" + encodeURIComponent(image.id);
        return {
          link: `<a data-nav href="${escape(siteUrl(path))}" aria-label="${escape(title)}"><img src="${src(image.src)}" alt="${escape(title)}"></a>`,
          tags: `<strong>${escape(mood)}</strong><span>${image.commercial ? t("可商用", "Commercial use") : t("查看素材许可", "See license")}</span>`,
          reason: p.reason || (lang === "en" ? image.scene_en : image.scene) || "",
        };
      }
      function displayRecord(fresh = false) {
        if (!record) { output.innerHTML = emptyState; return; }
        const lines = (record.article || "").split(/\r\n|[\n\r\v\f\u001c-\u001e\u0085\u2028\u2029]/);
        const cards = record.placements.map(p => {
          const preview = placementPreview(p);
          const editActions = record.editable ? `<div class="match-actions">
            <button type="button" class="wb-quiet" data-edit="replace" data-line="${p.paragraph}" ${p.can_replace ? "" : "hidden"}>${t("换一张", "Swap image")}</button>
            <button type="button" class="wb-quiet" data-edit="preview" data-line="${p.paragraph}" hidden>${t("新图未加载，重试预览", "New image unavailable. Retry preview")}</button>
            <button type="button" class="wb-quiet" data-edit="remove" data-line="${p.paragraph}">${t("移除", "Remove")}</button></div>` : "";
          return `<article class="match-placement">${preview.link}
            <div><div class="match-tags">${preview.tags}</div>
            ${lines[p.paragraph] ? "<blockquote>“" + escape(lines[p.paragraph]) + "”</blockquote>" : ""}<p data-image-reason ${preview.reason ? "" : "hidden"}>${escape(preview.reason)}</p>${editActions}</div></article>`;
        }).join("");
        const emptyMessage = fresh ? (quota
          ? t("没有匹配到适合的图片，本次未使用免费次数。", "No matching images. Your free allowance is unchanged.")
          : t("没有匹配到适合的图片，本次使用 0 额度。", "No matching images. This run used zero credits."))
          : t("当前稿件没有插图。", "This article has no images.");
        const savedNote = record.editable && cards
          ? t("已存入最近配图。换图、移除均免费。", "Saved to your recent articles. You can swap or remove images for free.")
          : t("已存入最近配图。", "Saved to your recent articles.");
        output.innerHTML = '<p class="match-version-note" data-version-note role="status" hidden></p><p>' + savedNote + "</p>" + (cards || '<p class="wb-zero-result">' + emptyMessage + "</p>") +
          `<div class="match-manuscript"><div class="wb-panel-head"><h2 data-manuscript-title></h2></div>
          <div class="match-actions"><button type="button" class="wb-quiet" data-article-export="wechat">${t("复制到公众号", "Copy for WeChat")}</button>
          <button type="button" class="wb-quiet" data-article-export="cards">${t("导出图文卡", "Export image cards")}</button>
          <button type="button" class="wb-quiet" data-wb-copy-md>${t("复制 Markdown", "Copy Markdown")}</button></div>
          <textarea class="wb-md-output" readonly rows="10" aria-label="Markdown"></textarea></div>`;
        $(".wb-md-output").value = record.markdown;
        syncRecordVersion();
      }
      async function revealReplacement(card, placement) {
        const preview = placementPreview(placement);
        const holder = document.createElement("div");
        holder.innerHTML = preview.link;
        const image = holder.querySelector("img"), retry = card.querySelector('[data-edit="preview"]');
        try {
          await image.decode();
        } catch {
          if (card.isConnected) {
            retry.hidden = false;
            notify(t("换图已保存，暂时显示上一张预览。", "Swap saved. The previous preview is still shown."));
          }
          return;
        }
        if (!card.isConnected) return;
        const link = card.querySelector("a"), reason = card.querySelector("[data-image-reason]");
        image.classList.add("match-image-swapped");
        link.href = holder.firstElementChild.href;
        link.setAttribute("aria-label", image.alt);
        link.replaceChildren(image);
        card.querySelector(".match-tags").innerHTML = preview.tags;
        reason.textContent = preview.reason;
        reason.hidden = !preview.reason;
        if (document.activeElement === retry) {
          card.querySelector(placement.can_replace ? '[data-edit="replace"]' : '[data-edit="remove"]').focus({preventScroll:true});
        }
        retry.hidden = true;
        notify(t("换图已保存", "Image swap saved"));
      }
      function versionNotice() {
        if (!record) return "";
        if (article.value !== (record.article || "").replace(/\r\n?/g, "\n"))
          return t("正文已修改。", "The article text has changed.");
        const originalCount = Math.min(record.count, eligible || 8);
        if (Number(form.elements.count.value) !== originalCount || form.elements.commercial.checked !== record.commercial ||
            form.elements.folder_id.value !== (record.folder_id || ""))
          return t("配图设置已修改。", "The image settings have changed.");
        return "";
      }
      function syncRecordVersion() {
        const note = output.querySelector("[data-version-note]");
        if (!note) return;
        const notice = versionNotice();
        note.hidden = !notice;
        const text = notice && notice + t(" 当前显示上次的成稿。要使用本次修改，请重新配图。", " This is the previous version. Illustrate again to include your changes.");
        if (note.textContent !== text) note.textContent = text;
        output.querySelector("[data-manuscript-title]").textContent = notice
          ? t("上次配图的成稿", "Previous illustrated version") : t("配好图的文章", "Illustrated article");
      }
      const versionDialog = $(".match-version-dialog");
      $("[data-cancel-export]").onclick = () => versionDialog.close();
      function verifyExport(perform) {
        if (versionDialog.open) return;
        const notice = versionNotice();
        if (!notice) return perform(false);
        $("#match-version-detail").textContent = notice + t(" 继续将使用上次配图时的文字和图片。", " Continuing will use the text and images from the last illustration.");
        $("[data-confirm-export]").onclick = () => { versionDialog.close(); perform(true); };
        versionDialog.showModal();
      }
      output.onclick = async event => {
        const button = event.target.closest("button");
        if (!button || !record || submitting || editing) return;
        if (button.matches("[data-article-export], [data-wb-copy-md]")) {
          const savedRecord = record;
          verifyExport(async confirmed => {
            if (button.hasAttribute("data-wb-copy-md")) {
              try { await clipboard(savedRecord.markdown); button.textContent = t("已复制", "Copied"); }
              catch { $(".wb-md-output")?.focus(); $(".wb-md-output")?.select(); }
              return;
            }
            try {
              const {openArticleExport} = await import("./article-export.js");
              if (!active() || !button.isConnected || versionDialog.open || editing || submitting || record !== savedRecord) return;
              const open = () => openArticleExport(savedRecord, lang, button.dataset.articleExport, w);
              // The user can edit the draft while the preview module downloads.
              if (confirmed) open(); else verifyExport(open);
            } catch (error) { if (active()) feedback(error); }
          });
          return;
        }
        const action = button.dataset.edit;
        if (!action) return;
        editing = true;
        showAllowance();
        output.querySelectorAll("button").forEach(b => b.setAttribute("aria-disabled", "true"));
        output.setAttribute("aria-busy", "true");
        feedback();
        try {
          const paragraph = Number(button.dataset.line);
          if (action !== "preview") {
            const changed = await post(recordPath(record.id) + "/edit", {action, paragraph, revision: record.revision});
            if (!active()) return;
            record = changed;
          }
          if (action === "remove") {
            displayRecord();
            notify(t("修改已保存", "Changes saved"));
          } else {
            $(".wb-md-output").value = record.markdown;
            output.querySelector("[data-wb-copy-md]").textContent = t("复制 Markdown", "Copy Markdown");
            syncRecordVersion();
            const placement = record.placements.find(p => p.paragraph === paragraph);
            await revealReplacement(button.closest(".match-placement"), placement);
            if (!active()) return;
            // A swap can use another paragraph's only available alternative.
            for (const p of record.placements) {
              const swap = output.querySelector(`[data-edit="replace"][data-line="${p.paragraph}"]`);
              if (!p.can_replace && document.activeElement === swap)
                swap.parentElement.querySelector('[data-edit="remove"]').focus({preventScroll:true});
              swap.hidden = !p.can_replace;
            }
          }
        } catch (error) {
          if (!active()) return;
          if (error.status === 409) {
            try {
              const latest = await api(recordPath(record.id));
              if (active()) { record = latest; displayRecord(); }
            } catch (refreshError) { error = refreshError; }
          }
          if (error.status === 404) { record = null; remember(); displayRecord(); }
          feedback(error);
        } finally {
          editing = false;
          if (active()) {
            output.removeAttribute("aria-busy");
            output.querySelectorAll("button[aria-disabled]").forEach(b => b.removeAttribute("aria-disabled"));
            showAllowance();
          }
        }
      };
      if (record) {
        displayRecord();
        remember();
      } else if (restoreError) {
        if (restoreError.status === 404 && saved.recordId === recordId) forgetArticleDraft();
        feedback(restoreError);
      }
      form.onsubmit = async e => {
        e.preventDefault();
        if (submit.disabled || !eligible) return;
        const source = {article: article.value, count: Number(form.elements.count.value), commercial: form.elements.commercial.checked};
        if (form.elements.folder_id.value) source.folder_id = form.elements.folder_id.value;
        remember();
        submitting = true;
        showAllowance();
        output.setAttribute("aria-busy", "true");
        output.innerHTML = state(loadingLabel, t("正在查找适合段落的图片。", "Finding reactions for your paragraphs."));
        feedback();
        try {
          const r = await submitWork("/api/v1/match", source);
          if (!active()) return;
          record = r;
          remember();
          const url = new URL(location.href);
          url.searchParams.set("record", record.id);
          url.searchParams.delete("folder");
          history.replaceState(history.state, "", url);
          quota = r.article_match_quota || null;
          balance = r.credits;
          lastCount = r.placements.length;
          showAllowance();
          scheduleReset();
          displayRecord(true);
          await refreshUser().catch(() => {});
        } catch (error) {
          if (active()) {
            displayRecord();
            feedback(error);
            if (error.status === 429 && quota) await refreshAllowance();
          }
        } finally {
          output.removeAttribute("aria-busy");
          submitting = false;
          if (active()) showAllowance();
        }
      };
      return;
    }
    if (page === "library") {
      if (!user) {
        navigate(loginPath, true);
        return;
      }
      setLoading();
      const folderPanel = '<section class="studio-library-group wb-material-folders" data-section="folders"></section>';
      const mountFolders = (favorites, standalone = false) => mountMaterialFolders($('[data-section="folders"]'), {
        api, t, escape, label, mediaCard, go, selectOpt, favorites, standalone,
      });
      if (params.get("tab") === "folders") {
        const favorites = await api("/api/favorites");
        if (!active()) return;
        w.innerHTML = '<nav class="library-folder-back">' +
          go("/library", t("← 返回我的图库", "← Back to my library"), "wb-secondary") + '</nav>' + folderPanel;
        mountFolders(favorites.items, true);
        return;
      }
      const [library, saved] = await Promise.all([
        api("/api/library"),
        api("/api/favorites"),
      ]);
      if (!active()) return;
      const sectionHead = (name, count) =>
        "<h2>" + name + " <small>" + escape(count) + "</small></h2>";
      w.innerHTML =
        '<div class="library-overview-head">' + heading(
          t("私人图库", "Private library"),
          t(
            "找回配过图的文章，查看你收藏、上传和生成的图片。",
            "Reopen illustrated articles and browse your saved, uploaded and generated images.",
          ),
        ) + go("/library?tab=folders", t("打开我的素材夹", "Open my folders"), "wb-secondary") + '</div>' +
        '<section class="studio-library-group" aria-labelledby="recent-match-title"><h2 id="recent-match-title">' +
        t("最近配图", "Recent illustrated articles") +
        '</h2><div data-match-history></div><p class="wb-feedback" data-history-status role="status"></p></section>' +
        folderPanel +
        '<section class="studio-library-group" data-section="favorites">' +
        sectionHead(t("我的收藏", "My favorites"), size(saved.items.length)) +
        '<div data-library-list></div></section><section class="studio-library-group" data-section="files">' +
        sectionHead(
          t("我的上传", "My uploads"),
          size(library.used) + " / " + size(library.capacity),
        ) +
        "<p>" +
        t(
          "上传自有或已获许可的图片，放进私人图库随时使用。",
          "Upload your own or licensed images to use them in your private library.",
        ) +
        '</p><form class="wb-upload-form">' +
        field(
          t("选择图片", "Choose image"),
          '<input type="file" required name="file" accept="image/png,image/jpeg,image/gif,image/webp">',
          t(
            "PNG、JPEG、GIF、WebP；最大 4 MB。",
            "PNG, JPEG, GIF or WebP, up to 4 MB.",
          ),
        ) +
        field(
          t("标题", "Title"),
          '<input name="title" required maxlength="100" placeholder="' +
            t("例如，打哈欠的猫", "A cat yawning") +
            '">',
        ) +
        field(
          t("标签", "Tags"),
          '<input name="tags" maxlength="300" placeholder="' +
            t("猫，困，周一", "cat, sleepy, Monday") +
            '">',
          t(
            "用逗号分隔，方便日后搜索。",
            "Separate tags with commas for search.",
          ),
        ) +
        field(
          t("图片许可（选填）", "Image license (optional)"),
          '<select name="license">' +
            [
              ["private", t("未指定", "Unspecified")],
              [
                "owner",
                t("本人原创，保留权利", "Original, all rights reserved"),
              ],
              ["CC0-1.0", "CC0 1.0"],
              ["CC-BY-4.0", "CC BY 4.0"],
              ["CC-BY-SA-4.0", "CC BY-SA 4.0"],
            ]
              .map(([k, v]) => selectOpt(k, v, "private"))
              .join("") +
            "</select>",
        ) +
        '<label class="wb-check"><input type="checkbox" required name="rights">' +
        t(
          "我拥有这张图，或已获得上传和使用许可。",
          "I own this image or have permission to upload and use it.",
        ) +
        '</label><button type="submit" class="wb-primary">' +
        t("保存到私人图库", "Save to my library") +
        '</button><p class="wb-feedback" data-upload-error role="status"></p></form><div data-library-list></div></section>' +
        info;
      const foldersView = mountFolders(saved.items);
      const historyList = $("[data-match-history]");
      let historyItems = [], historyTotal = 0, loadingHistory = false;
      function drawHistory() {
        historyList.innerHTML = historyItems.length
          ? historyItems.map(item => {
              const url = siteUrl((lang === "zh" ? "/zh" : "") + "/match?record=" + encodeURIComponent(item.id));
              return `<article class="match-history-row"><div><a data-nav href="${escape(url)}">${escape(item.title || t("未命名文章", "Untitled article"))}</a>
                <small>${escape(dateText(item.created, lang))} · ${t(`${item.count} 张图`, `${item.count} images`)}</small></div>
                <div class="match-actions"><button class="wb-quiet" type="button" data-export-article="${escape(item.id)}">${t("发布与导出", "Publish & export")}</button>
                <button class="wb-quiet" type="button" data-copy-article="${escape(item.id)}">${t("复制 Markdown", "Copy Markdown")}</button>
                <button class="wb-quiet" type="button" data-delete-article="${escape(item.id)}">${t("删除", "Delete")}</button></div></article>`;
            }).join("")
          : '<p class="studio-empty-library">' + t("还没有配过图的文章。", "No illustrated articles yet.") + " " +
              go("/match", t("去配图", "Illustrate an article"), "wb-quiet") + "</p>";
        if (historyItems.length < historyTotal)
          historyList.insertAdjacentHTML("beforeend", '<button type="button" class="wb-quiet" data-more-articles>' + t("加载更多", "Load more") + "</button>");
      }
      async function loadHistory(reset = false) {
        if (loadingHistory) return;
        loadingHistory = true;
        feedback("", "[data-history-status]");
        historyList.setAttribute("aria-busy", "true");
        try {
          const result = await api("/api/matches?limit=20&offset=" + (reset ? 0 : historyItems.length));
          if (!active()) return;
          historyItems = reset ? result.items : historyItems.concat(result.items);
          historyTotal = result.total;
          drawHistory();
        } catch (error) {
          if (active()) {
            feedback(error, "[data-history-status]");
            if (!historyItems.length) historyList.innerHTML = '<button class="wb-quiet" type="button" data-more-articles>' + t("重新加载", "Retry") + "</button>";
          }
        } finally {
          loadingHistory = false;
          historyList.removeAttribute("aria-busy");
        }
      }
      historyList.onclick = async event => {
        const button = event.target.closest("button");
        if (!button || loadingHistory || button.disabled) return;
        if (button.hasAttribute("data-more-articles")) { await loadHistory(); return; }
        const id = button.dataset.copyArticle || button.dataset.exportArticle || button.dataset.deleteArticle;
        if (!id) return;
        const remove = button.hasAttribute("data-delete-article");
        if (remove && !confirm(t("永久删除这篇配图记录？", "Permanently delete this illustrated article?"))) return;
        button.disabled = true;
        const path = "/api/matches/" + encodeURIComponent(id);
        try {
          if (remove) {
            await api(path, {method: "DELETE"});
            if (articleDraft(user.id).recordId === id) forgetArticleDraft();
            if (active()) {
              historyItems = historyItems.filter(item => item.id !== id);
              historyTotal = Math.max(0, historyTotal - 1);
              drawHistory();
              notify(t("已删除配图记录", "Article deleted"));
            }
          } else {
            const result = await api(path);
            if (active() && button.dataset.exportArticle) {
              const {openArticleExport} = await import("./article-export.js");
              if (active()) openArticleExport(result, lang, "wechat", w);
            } else if (active()) {
              await clipboard(result.markdown);
              notify(t("已复制 Markdown", "Markdown copied"));
            }
          }
        } catch (error) {
          feedback(error, "[data-history-status]");
          if (error.status === 404) await loadHistory(true);
        } finally { button.disabled = false; }
      };
      loadHistory();
      for (const section of all('[data-section="favorites"], [data-section="files"]')) {
        const fav = section.dataset.section === "favorites",
          activeList = fav ? saved.items : library.items;
        const list = section.querySelector("[data-library-list]");
        if (activeList.length)
          list.insertAdjacentHTML(
            "beforebegin",
            field(
              t("在此列表中搜索", "Search this list"),
              '<input type="search" data-filter placeholder="' +
                t("输入标题或标签", "Enter a title or tag") +
                '">',
            ),
          );
        function draw() {
          const query = (section.querySelector("[data-filter]")?.value || "")
            .trim()
            .toLowerCase();
          const rows = activeList.filter((i) =>
            [i.title, i.title_en, ...(i.tags || []), ...(i.tags_en || [])]
              .join(" ")
              .toLowerCase()
              .includes(query),
          );
          list.innerHTML = rows.length
            ? '<div class="wb-grid">' +
              rows
                .map((i) =>
                  mediaCard(
                    i,
                    (fav && !i.id.startsWith("work-") ? '<button type="button" class="wb-quiet" data-file-image="' + escape(i.id) + '">' +
                      t("加入素材夹", "Add to folder") + '</button>' : '') +
                    '<button class="wb-remove" type="button" data-remove="' +
                      escape(i.id) +
                      '">' +
                      (fav
                        ? t("取消收藏", "Unsave")
                        : t("删除图片", "Delete image")) +
                      "</button>",
                  ),
                )
                .join("") +
              "</div>"
            : '<p class="studio-empty-library">' +
              (query
                ? t("没有匹配的图片。", "No matching images.")
                : fav
                  ? t(
                      "还没有收藏，去图库挑一张喜欢的表情吧。",
                      "No favorites yet. Find a reaction you like in the gallery.",
                    )
                  : t(
                      "还没有上传。上传一张图片或创建自己的表情。",
                      "No uploads yet. Upload an image or create a reaction.",
                    )) +
              " " +
              (query
                ? ""
                : go(
                    fav ? "/memes" : "/generate",
                    fav
                      ? t("浏览图库", "Browse gallery")
                      : t("去创作", "Create a reaction"),
                    "wb-quiet",
                  )) +
              "</p>";
          section.querySelectorAll("[data-file-image]").forEach(b => b.onclick = () => foldersView.chooseImage(b.dataset.fileImage));
          section.querySelectorAll("[data-remove]").forEach(
            (b) =>
              (b.onclick = async () => {
                if (
                  !fav &&
                  !confirm(
                    t(
                      "永久删除这张私人图片？引用它的私有链接也将失效。",
                      "Permanently delete this private image and invalidate its links?",
                    ),
                  )
                )
                  return;
                b.disabled = true;
                try {
                  await api(
                    (fav ? "/api/favorites/" : "/api/library/") +
                      encodeURIComponent(b.dataset.remove),
                    { method: "DELETE", headers: fav ? { "X-Moodisle-Favorite-Owner": String(user.id) } : {} },
                  );
                  await refreshUser();
                  navigate(fav ? "/library?tab=favorites" : "/library");
                } catch (err) {
                  feedback(err);
                  b.disabled = false;
                }
              }),
          );
        }
        draw();
        const filter = section.querySelector("[data-filter]");
        if (filter) filter.oninput = draw;
      }
      $(".wb-heading p").dataset.mobileAccount = user.email;
      const uploader = $(".wb-upload-form");
      uploader.insertAdjacentHTML("afterbegin", '<div class="studio-mobile-upload-intro"><strong>' +
        t("添加到私人库","Add to private library") + '</strong><p>' +
        t("只有你能看到上传的图片，也可以在制作表情时选择它们作为参考。",
          "Only you can see these uploads. Use them as references when creating reactions.") + '</p></div>');
      if (uploader) {
        uploader.elements.file.onchange = () => {
          const f = uploader.elements.file.files[0];
          if (f && !uploader.elements.title.value)
            uploader.elements.title.value = f.name
              .replace(/\.[^.]+$/, "")
              .slice(0, 100);
        };
        uploader.onsubmit = async (ev) => {
          ev.preventDefault();
          let b = uploader.querySelector("[type=submit]");
          if (b.disabled) return;
          pending(b, true);
          feedback("", "[data-upload-error]");
          try {
            const f = uploader.elements.file.files[0];
            if (!f || f.size > 4 * 1024 * 1024)
              throw Error(
                t("请选择 4 MB 以内的图片", "Choose an image under 4 MB"),
              );
            await submitWork("/api/library/upload", {
              title: uploader.elements.title.value,
              tags: uploader.elements.tags.value,
              license: uploader.elements.license.value,
              rights: uploader.elements.rights.checked,
              image: await readImage(f),
            });
            if (active()) {
              notify(t("图片已保存", "Image saved"));
              navigate("/library");
            }
          } catch (err) {
            feedback(err, "[data-upload-error]");
          } finally {
            pending(b, false);
          }
        };
      }
      return;
    }
    if (page === "pricing") {
      setLoading();
      const p = plansView(await api("/api/plans?lang=" + lang));
      if (!active()) return;
      if (!p.some(offer => offer.id !== "free" && offer.available)) {
        const plan = p.find(offer => offer.id === "free");
        const benefits = [
          [t("文章 AI 配图", "AI article matching"), t("每天 3 次", "3 times a day"),
           t("每篇成功配到图片计 1 次，北京时间零点恢复。", "A successful article counts once. Your allowance resets at midnight Beijing time.")],
          [t("创作额度", "Creative credits"), t("每月 ", "") + size(plan.credits) + t(" 额度", " credits a month"),
           t("AI 生图每张 500 额度，模板合成免费。", "AI generation costs 500 credits per image. Template composition is free.")],
          [t("私人图库", "Private library"), size(plan.capacity) + t(" 件作品", " works"),
           t("保存上传和生成的图片，随时重新打开。", "Save your uploads and generated images and reopen them anytime.")],
        ];
        w.innerHTML = heading(t("免费权益", "Free benefits"),
          t("浏览、搜索和下载免费。登录后可使用以下创作权益。", "Browse, search and download for free. Sign in to use these creative tools.")) +
          '<div class="wb-benefit-cards">' + benefits.map(([name, value, description]) =>
            '<section class="wb-panel"><h2>' + escape(name) + '</h2><strong>' + escape(value) + '</strong><p>' + escape(description) + '</p></section>').join("") +
          '</div><div class="wb-button-row wb-benefit-actions">' +
          go(user ? "/match" : "/login?mode=register&next=%2Fmatch", user ? t("打开文章配图", "Illustrate an article") : t("免费注册，开始配图", "Sign up to illustrate an article"), "wb-primary") +
          go("/memes", t("浏览图库", "Browse the library"), "wb-secondary") + '</div>';
        return;
      }
      let period = params.get("period") === "year" ? "year" : "month";
      function drawPlans() {
        const plans = p.filter((o) => o.id === "free" || o.interval === period),
          packs = p.filter((o) => o.interval === "once");
        w.innerHTML =
          heading(
            t("选择适合你的创作套餐", "Choose your creative plan"),
            t(
              "浏览、搜索和下载免费。免费账号还可以每天为文章做 3 次 AI 配图。",
              "Browse, search and download for free. Free accounts can also use AI article matching 3 times a day.",
            ),
          ) +
          '<div class="studio-pricing-hero">' +
          (user
            ? ""
            : go(
                "/login?mode=signup&next=%2Fpricing",
                t("免费开始", "Get started for free"),
                "wb-primary",
              )) +
          '<div class="studio-year-note">' +
          t(
            "按年订阅可享 12 个月使用时间，只需支付 10 个月费用。",
            "Pay for ten months and enjoy twelve when you choose annual billing.",
          ) +
          "</div></div>" +
          (user
            ? '<div class="wb-pricing-balance">' +
              escape(user.plan.toUpperCase()) +
              " · " +
              size(user.credits) +
              " " +
              t("可用额度", "credits") +
              go(
                "/dashboard?tab=billing",
                t("我的账单", "Billing"),
                "wb-quiet",
              ) +
              "</div>"
            : "") +
          '<div class="wb-period wb-demo-tabs" aria-label="' +
          t("计费周期", "Billing period") +
          '">' +
          [
            ["month", t("月付", "Monthly")],
            ["year", t("年付 · 省 17%", "Yearly · save 17%")],
          ]
            .map(
              ([k, n]) =>
                '<button type="button" data-period="' +
                k +
                '" aria-pressed="' +
                (k === period) +
                '">' +
                n +
                "</button>",
            )
            .join("") +
          "</div>" +
          '<div class="wb-plans wb-tier-grid">' +
          plans
            .map(
              (o) =>
                '<article class="wb-panel wb-plan ' +
                (o.tier === "pro" ? "is-featured" : "") +
                '"><h2>' +
                escape(o.name) +
                (o.tier === "pro"
                  ? '<small class="studio-recommended">' +
                    t("推荐", "Popular") +
                    "</small>"
                  : "") +
                '</h2><p class="studio-audience">' +
                ({
                  free: t(
                    "先试试自己的第一张表情。",
                    "Try your first reaction.",
                  ),
                  hobby: t(
                    "适合日常创作和轻量使用。",
                    "For everyday, occasional creation.",
                  ),
                  pro: t(
                    "适合高频创作与内容发布。",
                    "For frequent creators and publishers.",
                  ),
                  scale: t(
                    "适合大批量创作与高额度需求。",
                    "For high-volume creative work.",
                  ),
                }[o.tier] ||
                  (o === plans.at(-1)
                    ? t(
                        "适合大批量创作与高额度需求。",
                        "For high-volume creative work.",
                      )
                    : t(
                        "适合日常创作和轻量使用。",
                        "For everyday creative work.",
                      ))) +
                '</p><div class="wb-price">' +
                money(o) +
                "<small>" +
                (period === "year" && o.id !== "free"
                  ? t("/ 年", " / year")
                  : t("/ 月", " / month")) +
                "</small></div><strong>" +
                size(o.credits) +
                t(" 额度 / 月", " credits per month") +
                "</strong>" +
                '<ul class="wb-features"><li>' +
                t("每月最多 ", "Up to ") +
                size(o.credits / 500) +
                t(" 张 AI 生图", " generated images / month") +
                "</li><li>" +
                (o.id === "free" ? freeMatchOffer :
                  t("或最多 ", "Or up to ") + size(o.credits / 20) + t(" 张文章插图", " article illustrations")) +
                "</li><li>" +
                t("私人图库 ", "Private library: ") +
                size(o.capacity) +
                t(" 张", " images") +
                "</li><li>" +
                t("每分钟 ", "Up to ") +
                size(o.rpm) +
                t(" 次制作请求", " studio requests / min") +
                "</li></ul>" +
                offerButton(o) +
                '<small class="studio-plan-terms">' +
                (o.id === "free"
                  ? t("注册即送，每月重置", "Free on signup, refreshed monthly")
                  : lang === "en"
                    ? "Recurring subscription, manage in Billing"
                    : "人民币预付套餐，到期不自动扣费") +
                "</small></article>",
            )
            .join("") +
          "</div>" +
          packOffers(packs) +
          info +
          '<section class="wb-panel wb-cost"><h2>' +
          t("各项功能如何计费", "Credit rates") +
          "</h2><dl>" +
          [
            [
              t(
                "网页搜图、下载、上传、收藏、模板合成",
                "Web search, downloads, uploads, favorites & templates",
              ),
              t("免费", "Free"),
            ],
            [
              t("免费账号文章 AI 配图", "AI article matching on the free plan"),
              t("每天 3 次，每次可配多张", "3 runs per day, with multiple images per run"),
            ],
            [
              t("付费账号文章配图或本地匹配", "Paid-plan or local article matching"),
              t("每插入一张图使用 20 额度", "20 credits per image placed"),
            ],
            [
              t("AI 生图", "AI image generation"),
              t("500 额度 / 成功生成一张", "500 credits per successful image"),
            ],
          ]
            .map(([a, b]) => "<div><dt>" + a + "</dt><dd>" + b + "</dd></div>")
            .join("") +
          "</dl></section>" +
          (user
            ? ""
            : '<section class="studio-register-banner"><h2>' +
              t(
                "免费注册，每月领取 1,000 额度",
                "Start free with 1,000 credits each month",
              ) +
              "</h2><p>" +
              t(
                "收藏表情、建立私人图库，为文章配图。",
                "Save reactions, build a private library and illustrate your writing.",
              ) +
              "</p>" +
              go(
                "/login?mode=signup&next=%2Fpricing",
                t("免费注册", "Sign up free"),
                "wb-primary",
              ) +
              "</section>") +
          faq([
            [
              t("什么是额度？", "What are credits?"),
              t(
                "额度用于 AI 生图、付费账号文章配图和本地匹配。免费账号的文章 AI 配图另按每日次数计算。",
                "Credits cover AI image generation, paid-plan article matching and local matching. Free AI article matches have a separate daily allowance.",
              ),
            ],
            [
              t("套餐额度何时重置？", "When do credits renew?"),
              t(
                "按月补充套餐额度。在控制台可查看下次重置日，单独购买的额度包可以跨月使用。",
                "Your allowance renews monthly. Find your reset date in the dashboard. Purchased credit packs carry over.",
              ),
            ],
            [
              t("生成失败也会收费吗？", "What if generation fails?"),
              t(
                "失败的任务会退还预留额度。文章 AI 配图失败或没有匹配到图片，也不会用掉免费次数。",
                "Failed jobs release their reserved credits. AI matching runs that fail or return no images also keep your free match available.",
              ),
            ],
            [
              t("如何查看账单？", "Where can I find my billing history?"),
              t(
                "登录后在控制台选择「套餐与账单」，即可查看已完成的支付。",
                "Open Billing in your dashboard to view completed payments.",
              ),
            ],

            [
              t("月付和年付有什么区别？", "Monthly or yearly?"),
              t(
                "年付按十个月价格提供十二个月使用时间，两者都按月补充额度。本站预付方案到期后返回免费套餐。",
                "USD plans renew automatically each month or year. Yearly billing costs ten monthly payments; credits refill monthly. Manage or cancel your subscription in Billing.",
              ),
            ],
            [
              t(
                "已有付费期限时再购买会怎样？",
                "What if I already have a paid term?",
              ),
              t(
                "升级当前预付套餐可按显示的差价立即生效，保持到期日及当月已用额度。续费和降级接在已购期限后。额度包付款后直接增加余额。",
                "Manage recurring plan changes in the billing portal. Packs increase your balance immediately. If you have a CNY prepaid plan, you can switch to recurring billing when the term ends.",
              ),
            ],
            [
              t("图片可以商用吗？", "May I use an image commercially?"),
              t(
                "查看图片详情中的许可和署名要求。付费额度购买的是站内制作服务。",
                "Check the individual license and attribution on the image detail page. Plan credits pay for creation services.",
              ),
            ],
            [
              t("为什么不能付款？", "Why is checkout unavailable?"),
              t(
                "只有站点配置收款服务并启用相应商品后，付款按钮才会开放。",
                "Checkout opens when the site has configured the payment provider and the corresponding product.",
              ),
            ],
          ]);
        all("[data-period]").forEach(
          (b) =>
            (b.onclick = () => {
              period = b.dataset.period;
              const url = new URL(location.href);
              url.searchParams.set("period", period);
              history.replaceState(history.state, "", url);
              drawPlans();
            }),
        );
        bindCheckout("/pricing?period=" + period);
      }
      drawPlans();
      return;
    }
    if (page === "dashboard") {
      if (!user) {
        navigate(
          "/login?next=" +
            encodeURIComponent(
              params.has("tab") ? ret : "/dashboard?tab=overview",
            ),
          true,
        );
        return;
      }
      const rawTab = params.get("tab"),
        tab = ["overview", "usage", "billing", "requests"].includes(rawTab)
          ? rawTab
          : "overview";
      setLoading();
      const [me, detail, payments, offers] = await Promise.all([
        api("/api/me"),
        api("/api/usage"),
        tab === "billing"
          ? api("/api/billing/history")
          : Promise.resolve({ items: [] }),
        tab === "billing"
          ? api("/api/plans?lang=" + lang)
          : Promise.resolve({ items: [] }),
      ]);
      if (!active()) return;
      const u = me.user;
      if (!u) {
        w.innerHTML = authMessage();
        return;
      }
      const spent = (detail.daily || []).reduce(
        (sum, d) => sum + Number(d.amount || 0),
        0,
      );
      const nav = [
        ["overview", t("概览", "Overview")],
        ["usage", t("用量", "Usage")],
        ["billing", me.capabilities?.payments ? t("套餐与账单", "Billing") : t("额度明细", "Credit balance")],
      ];
      if (me.capabilities?.review_requests) nav.push(["requests", t("缺图点单榜", "Image requests")]);
      w.innerHTML =
        '<div class="wb-account-head">' +
        heading(
          t("控制台", "Dashboard"),
          t(
            "查看你的额度、用量与套餐。",
            "Review your credits, usage and plan.",
          ) +
            " · " +
            u.email,
        ) +
        '<button type="button" class="wb-secondary" data-wb-logout>' +
        t("退出登录", "Sign out") +
        '</button></div><div class="wb-tabs">' +
        nav
          .map(([id, name]) =>
            go(
              "/dashboard?tab=" + id,
              name,
              tab === id ? "wb-tab selected" : "wb-tab",
            ),
          )
          .join("") +
        "</div><div data-dash-body></div>" +
        info;
      $(".wb-heading p").dataset.mobileAccount = u.email;
      $("[data-wb-logout]").insertAdjacentHTML("beforebegin", go("/pricing", String(u.plan).toUpperCase() +
        " · " + (me.capabilities?.payments ? t("升级","Upgrade") : t("免费权益","Free benefits")), "studio-mobile-plan wb-secondary"));
      $("[data-wb-logout]").onclick = async (ev) => {
        const b = ev.currentTarget;
        b.disabled = true;
        try {
          await post("/api/logout");
          drafts.clear();
          await refreshUser();
          navigate("/");
        } catch (e) {
          feedback(e);
          b.disabled = false;
        }
      };
      w.dataset.dashboardTab = tab;
      $(".wb-tabs .selected")?.setAttribute("aria-current", "page");
      const body = $("[data-dash-body]"),
        history = detail.items || [],
        daily = detail.daily || [];
      if (tab === "requests") {
        if (!me.capabilities?.review_requests) {
          body.innerHTML = state(t("没有查看权限", "Access restricted"), t("只有已授权的运营账号可以查看点单榜。", "Only authorized reviewers can view requests."));
          return;
        }
        const { showRequestRanking } = await import("./material-requests.js");
        if (active()) await showRequestRanking(body, {api, t, e: escape});
        return;
      }
      function recordTable(title, headers, rows, empty) {
        return (
          '<section class="wb-panel"><h2>' +
          escape(title) +
          "</h2>" +
          '<div class="wb-table-scroll"><table class="wb-table"><thead><tr>' +
          headers.map((c) => "<th>" + escape(c) + "</th>").join("") +
          "</tr></thead><tbody>" +
          (rows.length
            ? rows
                .map(
                  (row) =>
                    "<tr>" +
                    row.map((v) => "<td>" + escape(v) + "</td>").join("") +
                    "</tr>",
                )
                .join("")
            : '<tr><td colspan="' +
              headers.length +
              '">' +
              escape(empty) +
              "</td></tr>") +
          "</tbody></table></div>" +
          "</section>"
        );
      }
      function usageTable() {
        const actionName = (a) =>
          ({
            generate: t("AI 生图", "Image generation"),
            match: t("文章配图", "Article matching"),
            compose: t("模板合成", "Template composition"),
            upload: t("上传图片", "Image upload"),
          })[a] || a;
        return (
          '<section class="wb-panel"><h2>' +
          t("最近调用", "Recent requests") +
          "</h2>" +
          (history.length
            ? '<div class="wb-table-scroll"><table class="wb-table"><thead><tr><th>' +
              t("日期", "Date") +
              "</th><th>" +
              t("操作", "Action") +
              "</th><th>" +
              t("消耗额度", "Credits used") +
              "</th></tr></thead><tbody>" +
              history
                .map(
                  (row) =>
                    "<tr><td>" +
                    escape(dateText(row.created, lang)) +
                    "</td><td>" +
                    escape(actionName(row.action)) +
                    "</td><td>" +
                    (row.amount > 0 ? "−" : "") +
                    size(row.amount) +
                    "</td></tr>",
                )
                .join("") +
              "</tbody></table></div>"
            : '<p class="wb-muted">' +
              t("还没有额度消费记录。", "No credit usage recorded yet.") +
              "</p>") +
          "</section>"
        );
      }
      function activity() {
        if (!daily.length) return "";
        const max = Math.max(...daily.map((d) => Number(d.amount)), 1);
        return (
          '<section class="wb-panel"><h2>' +
          t("每日用量 · 近 30 天（UTC）", "Daily usage · last 30 days (UTC)") +
          '</h2><div class="wb-chart" role="list">' +
          daily
            .map(
              (d) =>
                '<span role="listitem" aria-label="' +
                escape(d.date + " · " + d.amount) +
                '" title="' +
                escape(d.date + " · " + d.amount) +
                '" style="--bar:' +
                Math.max(
                  2,
                  Math.min(100, (100 * Number(d.amount || 0)) / max),
                ) +
                '%"></span>',
            )
            .join("") +
          '</div><div class="wb-axis"><span>' +
          escape(daily[0].date) +
          "</span><span>" +
          escape(daily.at(-1).date) +
          "</span></div></section>"
        );
      }
      if (tab === "overview") {
        body.innerHTML =
          '<div class="wb-metrics">' +
          [
            [
              t("剩余额度", "Remaining credits"),
              size(u.credits),
              t("套餐余额 ", "Plan ") +
                size(u.monthly_credits) +
                t(" · 额度包 ", " · Packs ") +
                size(u.pack_credits),
            ],
            [
              t("当前套餐本月额度", "Current monthly allowance"),
              size(u.monthly_credits) + " / " + size(u.monthly_limit),
              String(u.plan).toUpperCase() +
                " · " +
                t("重置于 ", "Resets ") +
                dateText(u.reset_at, lang),
            ],
            [
              t("近 30 天用量", "Last 30 days"),
              size(spent),
              t("每分钟最多 ", "Up to ") +
                size(u.rpm) +
                t(" 次制作请求", " studio requests per minute"),
            ],
          ]
            .map(
              ([a, b, c]) =>
                '<div class="wb-metric"><span>' +
                escape(a) +
                "</span><strong>" +
                escape(b) +
                "</strong><small>" +
                escape(c) +
                "</small></div>",
            )
            .join("") +
          '</div><section class="wb-panel studio-upgrade"><div><h2>' +
          (me.capabilities?.payments ? t("需要更多额度？", "Need more credits?") : t("每日免费配图", "Free daily article matching")) +
          "</h2><p>" +
          (me.capabilities?.payments ? t("升级套餐，获得更多月度额度和私人图库空间。", "Upgrade your plan for more monthly credits and private storage.") :
            t("免费账号每天可为 3 篇文章配图，北京时间零点恢复。", "Free accounts can illustrate 3 articles per day. The allowance resets at midnight Beijing time.")) +
          "</p></div>" +
          go("/pricing", me.capabilities?.payments ? t("查看套餐", "View plans") : t("查看免费权益", "Free benefits"), "wb-primary") +
          "</section>" +
          activity() +
          '<section class="wb-panel"><h2>' +
          t("快速开始", "Quick start") +
          '</h2><div class="wb-button-row">' +
          go("/generate", t("生成表情包", "Create a sticker"), "wb-primary") +
          go("/match", t("文章配图", "Illustrate an article"), "wb-secondary") +
          go("/library", t("私人图库", "My library"), "wb-secondary") +
          "</div></section>";
        const remaining = document.createElement("progress");
        remaining.className = "studio-mobile-progress";
        remaining.max = Math.max(1, Number(u.monthly_limit));
        remaining.value = Number(u.monthly_credits);
        remaining.setAttribute("aria-label", t("本月剩余套餐额度","Remaining monthly allowance"));
        body.querySelector(".wb-metric:nth-child(2) strong").after(remaining);
      } else if (tab === "usage") {
        const usage = detail.sources || [];
        const groups = usage.length
          ? [
              [
                t("网页", "Web"),
                size(usage.reduce((n, r) => n + r.calls, 0)),
                size(usage.reduce((n, r) => n + r.amount, 0)),
              ],
            ]
          : [];
        body.innerHTML =
          recordTable(
            t("按来源（近 30 天）", "Source · last 30 days"),
            [t("来源", "Source"), t("次数", "Requests"), t("额度", "Credits")],
            groups,
            t("近 30 天内没有使用记录。", "No usage in the last 30 days."),
          ) + usageTable();
      } else if (tab === "billing") {
        body.innerHTML =
          '<section class="wb-panel wb-cost studio-billing-current"><div><h2>' +
          t("当前套餐", "Current plan") +
          " · " +
          escape(String(u.plan).toUpperCase()) +
          "</h2><p>" +
          t("每月额度 ", "Monthly credits ") +
          size(u.monthly_limit) +
          t(" · 套餐余额 ", " · Plan balance ") +
          size(u.monthly_credits) +
          t(" · 额度包 ", " · Pack balance ") +
          size(u.pack_credits) +
          "</p><small>" +
          t("下次重置 ", "Next renewal ") +
          escape(dateText(u.reset_at, lang)) +
          (u.paid_until
            ? t(" · 套餐有效至 ", " · Plan through ") +
              escape(dateText(u.paid_until, lang))
            : "") +
          '</small></div><div class="wb-button-row">' +
          go("/pricing", me.capabilities?.payments ? t("查看套餐", "View plans") : t("查看免费权益", "Free benefits"), "wb-primary") +
          (u.billing_portal
            ? '<button type="button" class="wb-secondary" data-portal>' +
              t("管理订阅与账单", "Manage subscription & invoices") +
              "</button>"
            : "") +
          "</div></section>";
        const paid = payments.items.map((p) => [
          dateText(p.created, lang),
          (p.tier ? String(p.tier).toUpperCase() : t("额度包", "Credit pack")) +
            (p.upgrade_status
              ? p.upgrade_status === "review"
                ? t(" · 升级待核对", " · upgrade under review")
                : t(" · 补差升级", " · upgrade")
              : ""),
          p.price == null
            ? "—"
            : (p.currency === "USD" ? "US$" : "¥") + p.price,
          size(p.credits),
        ]);
        body.insertAdjacentHTML(
          "beforeend",
          recordTable(
            t("额度记录", "Credit history"),
            [
              t("日期", "Date"),
              t("事项", "Item"),
              t("实付金额", "Amount"),
              t("对应额度", "Credits"),
            ],
            paid,
            t("当前没有已完成的付款。", "No completed payments yet."),
          ),
        );
        body.insertAdjacentHTML(
          "beforeend",
          (me.capabilities?.payments ? packOffers(plansView(offers).filter((o) => o.interval === "once" && o.available)) : "") +
            info,
        );
        const mobileBilling = document.createElement("div");
        mobileBilling.className = "studio-mobile-billing";
        mobileBilling.innerHTML = '<small>' + t("当前套餐","Current plan") + '</small><strong>' +
          escape(String(u.plan).toUpperCase()) + '</strong><span>' + t("每月 ","Monthly allowance ") +
          size(u.monthly_limit) + t(" 额度"," credits") + '</span>';
        body.querySelector(".studio-billing-current").prepend(mobileBilling);
        const packSection = body.querySelector(".wb-pack-group");
        if (packSection) {
          packSection.querySelector("p").dataset.mobileSummary = t("开通任一付费套餐后可加购。","Available with any paid plan.");
          body.querySelector(".wb-cost").after(packSection);
        }
        bindCheckout("/dashboard?tab=billing");
        const portal = $("[data-portal]");
        if (portal)
          portal.onclick = async () => {
            pending(portal, true);
            try {
              const r = await post("/api/billing/portal", { lang });
              const url = new URL(r.url);
              if (url.protocol !== "https:")
                throw Error(t("链接无效", "Invalid link"));
              location.assign(url.href);
            } catch (e) {
              feedback(e);
              pending(portal, false);
            }
          };
      }
      return;
    }
    w.innerHTML = state(
      t("页面不存在", "Page unavailable"),
      "",
      go("/", t("返回首页", "Go home"), "wb-primary"),
    );
  } catch (e) {
    if (active())
      w.innerHTML =
        heading(t("暂时无法加载", "Unable to load this page")) +
        state(
          t("加载失败", "Request failed"),
          e.message || t("请稍后重试", "Try again later"),
          go(ret, t("重新加载", "Retry"), "wb-secondary"),
        );
  }
}
