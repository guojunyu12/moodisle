import { siteUrl } from "./site-url.js";
const policies = {
  licensing: ["授权说明", "Image licenses"],
  dmca: ["版权与下架", "Rights & takedown"],
  terms: ["服务条款", "Service terms"],
  privacy: ["隐私政策", "Privacy"],
  refund: ["退款政策", "Payments & refunds"],
  contact: ["联系我们", "Contact"],
};
export async function renderHelp({
  view,
  page,
  parts,
  params,
  lang,
  t,
  e,
  href,
  api,
  grid,
  items,
}) {
  const a = (p, label, cl = "") =>
    `<a data-nav class="${cl}" href="${e(href(p))}">${e(label)}</a>`;
  if (page === "about") {
    const title = t("关于梗屿", "About Moodisle");
    const features = [
      ["/memes", t("找表情", "Find a reaction"),
        t("在图库里搜角色、心情或一句话。打开喜欢的图片，就能查看来源、复制或下载。",
          "Search the library by character, mood or phrase. Open an image to see its source, copy it or download it."),
        t("浏览表情包", "Browse the library")],
      ["/generate", t("做同款", "Make it your own"),
        t("选一张参考图，换上自己想说的话。做好的表情会保存在你的图库里。",
          "Choose a reference image and give it a caption of your own. Find the finished sticker in your library."),
        t("打开表情工作室", "Open the sticker maker")],
      ["/match", t("给文章配图", "Illustrate an article"),
        t("粘贴文章，按段落挑选合适的图。选好后，复制带图的 Markdown 就能接着排版。",
          "Paste a draft, choose a reaction for each passage, and copy the illustrated article as Markdown."),
        t("打开文章配图", "Open the illustration tool")],
    ];
    view.classList.add("about-page");
    view.innerHTML = `<section class="about-intro">
      <div><h1>${title}</h1><p>${t("梗屿是一个网页版表情包工作室。你可以给聊天找一张恰到好处的表情，在熟悉的角色上加一句自己的配文，也能为一整篇文章挑图。",
        "Moodisle is a sticker studio for the web. Find a reaction for the group chat, give a familiar character your own words, or pick images for a whole article.")}</p></div>
      <a data-nav class="about-example" href="${e(href("/meme/clockout-cat"))}">
        <img src="${siteUrl("/assets/clockout-cat-cutout.png")}" width="640" height="560" alt="${t("准备下班的橘猫", "An orange cat ready to clock out")}">
        <span>${t("准时下班", "Clocking out on time")} <span aria-hidden="true">↗</span></span>
      </a></section>
      <div class="about-features">${features.map(([path, name, description, label]) =>
        `<section><h2>${name}</h2><p>${description}</p>${a(path, label, "about-action")}</section>`
      ).join("")}</div>`;
    return title;
  }
  if (page === "guides") {
    const { renderGuideLibrary } = await import("./guide-library.js");
    return renderGuideLibrary({
      view,
      parts,
      params,
      lang,
      t,
      e,
      href,
      grid,
      items,
    });
  }
  view.classList.add("disc-surface", "disc-info", "info-" + page);
  const name = t(...policies[page]);
  const text = (h, p) => `<h2>${t(...h)}</h2><p>${t(...p)}</p>`;
  const licenses = [
    ...new Set(
      items.map((i) => i.license).filter((x) => typeof x === "string"),
    ),
  ].sort();
  const section = {
    licensing: () =>
      text(
        ["逐图查看授权", "Check each image"],
        [
          "公开图库在图片详情展示作者、来源和许可证。站内原创使用 Moodisle Original 标记。上传到私人图库的图片由上传者确认有权使用。",
          "Public images list their artist, source and license on the detail page. Original work is marked Moodisle Original. Upload only images you have permission to use.",
        ],
      ) +
      `<div class="license-table"><table><thead><tr><th>${t("许可证", "License")}</th><th>${t("可商用", "Commercial use")}</th><th>${t("要求署名", "Attribution required")}</th></tr></thead><tbody>${licenses
        .map((l) => {
          const list = items.filter((x) => x.license === l);
          const url = list
            .map((x) => x.license_url)
            .find((v) => /^https:\/\//.test(v || ""));
          const value = (key) =>
            list.every((v) => !!v[key])
              ? t("是", "Yes")
              : list.some((v) => v[key])
                ? t("逐图查看", "Varies by image")
                : t("否", "No");
          return `<tr><td>${url ? `<a target="_blank" rel="noreferrer" href="${e(url)}">${e(l)}</a>` : e(l)}</td><td>${value("commercial")}</td><td>${value("attribution_required")}</td></tr>`;
        })
        .join("")}</tbody></table></div>` +
      text(
        ["使用商用筛选", "Commercial-use filter"],
        [
          "勾选「可商用」后，图库按已记录的许可筛选。带署名要求的素材会在复制 Markdown 时附上署名。二次修改时请查看该作品的具体许可。",
          "The commercial filter uses the license recorded for each image. Markdown includes a credit line where required. Check the item’s license before adapting it.",
        ],
      ),
    dmca: () =>
      text(
        ["提交作品信息", "Identify the work"],
        [
          "在图片详情点「举报图片」，写明原作品、权利关系和问题。多张图片或其他权利问题可通过下方联系入口提交链接和说明。",
          "Select Report image on the detail page and identify the work, your rights and the concern. For multiple images, submit their links through the contact form.",
        ],
      ) +
      a(
        "/contact?kind=rights",
        t("提交版权问题", "Submit a rights request"),
        "btn light",
      ),
    terms: () =>
      text(
        ["账户与使用", "Accounts & use"],
        [
          "你可以搜索公开图库，登录后可收藏、管理私人图片和制作表情。上传图片前须确认拥有使用权。开放素材的使用条件以每张图片标注的许可为准。",
          "Browse the public library and sign in to save stickers, manage private images and create. Confirm your rights before uploading. Open-license assets carry their own terms.",
        ],
      ) +
      text(
        ["额度与支付", "Credits & checkout"],
        [
          "免费账号每天可用 3 次文章 AI 配图。AI 生图按张使用额度，模板合成免费。",
          "Free accounts can illustrate three articles daily. AI image generation uses credits per image. Template composition is free.",
        ],
      ) +
      a("/pricing", t("查看账户权益", "View account benefits"), "btn light"),
    privacy: () =>
      text(
        ["账户与作品", "Accounts & media"],
        [
          "本站保存账号邮箱、昵称、密码验证信息、收藏和私人作品。会话 Cookie 用于维持登录状态。公开热榜统计站内活动，私人作品仅对所属账号可见。配图后的原文与成稿保存在「我的图库 → 最近配图」，可在那里删除。在搜索页主动点单时，授权的运营人员可以查看求图词、点单原因及你填写的用途。",
          "The site stores account details, password verification data, favorites and private media. A session cookie keeps you signed in. Public trends aggregate site activity, while private works stay out of the public catalog. You can reopen or delete your source text and illustrated articles under My library → Recent articles. When you submit an image request, authorized reviewers can see its topic, reason and any note you include.",
        ],
      ) +
      text(
        ["模型和支付", "Model and payment providers"],
        [
          "选择在线模型功能时，你提交的文字和参考图会按任务需要发送至站点配置的模型服务。模板合成在本站处理。启用支付时，结账通过 Stripe 完成。",
          "Using the connected model shares your text or reference with the configured provider as required for the task. Template composition runs on this site. When payments are enabled, Stripe hosts checkout.",
        ],
      ) +
      a(
        "/contact?kind=privacy",
        t("提交数据请求", "Send a privacy request"),
        "btn light",
      ),
    refund: () =>
      text(
        ["检查扣费", "Check a charge"],
        [
          "制作或配图失败时，可在控制台查看实际消耗。申请核对付款时，请提供订单或收据编号、日期和联系邮箱。请勿提交银行卡号、密码或验证码。",
          "Check usage in the dashboard after a failed job. For payment review, include the order or receipt reference, date and contact email. Exclude card numbers, passwords and verification codes.",
        ],
      ) +
      text(
        ["取消订阅与退款申请", "Subscriptions & refunds"],
        [
          "已启用 Stripe 订阅的账号可在账单页打开管理入口。退款请求在本站登记，实际退款由运营方根据订单、交易状态和适用规则处理。",
          "Accounts with an active Stripe billing profile can open the billing portal. Refund requests are recorded for operator review of the order, transaction and applicable rules.",
        ],
      ) +
      a(
        "/contact?kind=refund",
        t("申请账单核对", "Request a review"),
        "btn light",
      ),
    contact: () =>
      `<form class="support-form"><label>${t("问题类型", "Topic")}<select name="kind">${[
        ["feedback", "网站反馈", "Site feedback"],
        ["refund", "账单与退款", "Billing"],
        ["privacy", "隐私与数据", "Privacy"],
        ["rights", "版权与下架", "Rights"],
      ]
        .map(
          ([k, z, n]) =>
            `<option value="${k}" ${params.get("kind") === k ? "selected" : ""}>${t(z, n)}</option>`,
        )
        .join(
          "",
        )}</select></label><label>${t("标题", "Subject")}<input name="subject" required maxlength="140"></label><label>${t("详细说明", "Details")}<textarea name="message" required minlength="5" maxlength="1800" rows="5"></textarea></label><label>${t("联系邮箱（选填）", "Contact email (optional)")}<input type="email" name="contact" maxlength="254"></label><button class="btn dark">${t("提交", "Submit")}</button><p role="status"></p></form>`,
  };
  const introductions = {
    terms: t(
      "本页说明梗屿网页版的账户、素材和制作服务。每张素材的授权信息可在图片详情查阅。",
      "These terms cover the Moodisle website, accounts and creation tools. Each image detail page lists its own usage terms.",
    ),
    privacy: t(
      "本页说明梗屿网页版在搜索、收藏、创作和结账时使用哪些数据，以及如何提交数据请求。",
      "Read how the Moodisle website handles account details, searches, saved images, creation tasks and checkout.",
    ),
    refund: t(
      "订阅、额度和使用明细可以在控制台核对。如果一笔交易和预期不符，保存收据编号并提交账单核对申请。",
      "Review subscriptions, credits and usage in the dashboard. If a charge looks different from what you expected, keep your receipt reference and submit a billing request.",
    ),
  };
  view.innerHTML = `<article class="info-panel pagehead"><h1>${name}</h1>${introductions[page] ? `<p class="policy-lead">${introductions[page]}</p>` : ""}${section[page]()}<nav class="help-links">${Object.keys(
    policies,
  )
    .filter((k) => k !== page)
    .map((k) => a("/" + k, t(...policies[k])))
    .join("")}</nav></article>`;
  const form = view.querySelector(".support-form");
  if (form)
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const btn = form.querySelector("button"),
        status = form.querySelector("[role=status]");
      btn.disabled = true;
      try {
        const res = await api("/api/support", {
          method: "POST",
          body: Object.fromEntries(new FormData(form)),
        });
        status.textContent =
          t("已登记，请保留编号 ", "Request recorded. Reference: ") +
          res.reference;
        form.reset();
      } catch (err) {
        status.textContent = err.message;
      } finally {
        btn.disabled = false;
      }
    };
  return name;
}
