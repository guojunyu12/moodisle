import { appPath } from "./site-url.js";

export function addRequestForm(view, { params, user, t, e, href, api }, term, missing) {
  const details = document.createElement("details");
  details.className = "material-request";
  details.open = params.get("request") === "1";
  const returnQuery = new URLSearchParams(params);
  returnQuery.set("request", "1");
  const page = appPath().replace(/^\/(?:zh|en)(?=\/|$)/, "") || "/search";
  const login = href("/login?next=" + encodeURIComponent(page + "?" + returnQuery));
  details.innerHTML = `<summary>${t("我想要这类图", "Request an image")}</summary>
    ${user ? `<form><label>${t("角色或场景", "Character or scene")}<input name="label" maxlength="80" required value="${e(term.slice(0,80))}"></label>
      <label>${t("点单原因", "Reason")}<select name="kind">
        <option value="missing"${missing ? " selected" : ""}>${t("图库里缺这种图", "The library is missing it")}</option>
        <option value="irrelevant"${missing ? "" : " selected"}>${t("搜到的图不合适", "The results don’t fit")}</option></select></label>
      <label>${t("打算怎么用（选填，供图库运营查看）", "How would you use it? (optional, visible to library reviewers)")}<textarea name="note" maxlength="240" rows="2"></textarea></label>
      <button class="btn dark" type="submit">${t("提交点单", "Submit request")}</button>
      <p role="status" aria-live="polite"></p></form>` :
      `<p>${t("登录后可以点单，同一账号每个词计一次。", "Sign in to request an image. Each account counts once per topic.")}</p><a data-nav class="btn light" href="${e(login)}">${t("登录后点单", "Sign in to request")}</a>`}`;
  const results = view.querySelector("[data-results]");
  results.before(details);
  const form = details.querySelector("form");
  if (!form) return;
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector("button");
    const status = form.querySelector('[role="status"]');
    if (button.disabled) return;
    button.disabled = true;
    status.textContent = t("正在提交…", "Submitting…");
    try {
      await api("/api/material-requests", {method:"POST", body:Object.fromEntries(new FormData(form))});
      status.textContent = t("已加入点单榜。更新用途不会重复计票。", "Request saved. Updating it won’t add an extra vote.");
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
}

export async function showRequestRanking(body, {api,t,e}) {
  body.innerHTML = `<section class="wb-panel"><h2>${t("缺图点单榜", "Image requests")}</h2>
    <p>${t("按点单的独立账号数排序。每个词显示最近三条用途说明。", "Ranked by distinct accounts. Each topic shows its three most recent notes.")}</p>
    <ol class="request-ranking"></ol><p role="status"></p><button type="button" class="wb-secondary" hidden>${t("加载更多", "Load more")}</button></section>`;
  const list = body.querySelector("ol");
  const status = body.querySelector('[role="status"]');
  const more = body.querySelector("button");
  let offset = 0;
  async function load() {
    more.disabled = true;
    status.textContent = t("正在读取…", "Loading…");
    try {
      const result = await api("/api/material-requests/ranking?limit=25&offset=" + offset);
      list.insertAdjacentHTML("beforeend", result.items.map(row =>
        `<li><strong>${e(row.label)}</strong><p>${e(t(`${row.people} 人点单 · 缺素材 ${row.missing} · 结果不合适 ${row.irrelevant}`,
            `${row.people} requested · Missing ${row.missing} · Poor matches ${row.irrelevant}`))}</p>
          ${row.notes.length ? "<ul>" + row.notes.map(note => "<li>" + e(note) + "</li>").join("") + "</ul>" : ""}</li>`).join(""));
      offset += result.items.length;
      status.textContent = offset ? "" : t("还没有用户点单。", "No requests yet.");
      more.textContent = t("加载更多", "Load more");
      more.hidden = !result.has_more;
    } catch (error) {
      status.textContent = error.message;
      more.hidden = false;
      more.textContent = t("重试", "Retry");
    } finally {
      more.disabled = false;
    }
  }
  more.onclick = load;
  await load();
}
