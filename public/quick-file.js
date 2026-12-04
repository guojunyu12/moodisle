// The newest save stays actionable until dismissed, filed, or cleared by the page.
let current;

export function clearFavoriteFolderAction(id) {
  if (!current || (id !== undefined && id !== current.id)) return;
  const { notice, dialog, positionEvents } = current;
  current = null;
  positionEvents?.abort();
  if (dialog?.open) dialog.close();
  dialog?.remove();
  notice.remove();
}

export function showFavoriteFolderAction({ id, name, api, t, notify, userId, getUserId, trigger }) {
  if (!userId || userId !== getUserId() || !id || id.startsWith("work-")) return;
  clearFavoriteFolderAction();
  const notice = document.createElement("aside");
  notice.className = "quick-file-notice";
  notice.innerHTML = `<div role="status"><strong>${t("已收藏", "Saved to favorites")}</strong><span></span></div>
    <button type="button" class="quick-file-open">${t("加入素材夹", "Add to folder")}</button>
    <button type="button" class="quick-file-dismiss" aria-label="${t("关闭提示", "Dismiss notification")}">×</button>`;
  notice.querySelector("span").textContent = name || "";
  const state = { id, name, api, t, notify, userId, getUserId, trigger, notice };
  current = state;
  notice.querySelector(".quick-file-open").onclick = () => openFolderPicker(state);
  notice.querySelector(".quick-file-dismiss").onclick = () => {
    clearFavoriteFolderAction(id);
    if (trigger?.isConnected) trigger.focus({ preventScroll: true });
  };
  document.body.append(notice);
  if (trigger?.isConnected) attachNoticeToHeart(state);
}

function attachNoticeToHeart(state) {
  const { notice, trigger } = state;
  const desktop = matchMedia("(min-width: 760px) and (hover: hover) and (pointer: fine)");
  const events = new AbortController();
  state.positionEvents = events;
  function place() {
    const rect = trigger.getBoundingClientRect();
    const width = document.documentElement.clientWidth;
    const height = document.documentElement.clientHeight;
    const centerY = rect.top + rect.height / 2;
    const beside = desktop.matches && trigger.isConnected && centerY >= 0 && centerY < height
      && rect.right > 0 && rect.left < width;
    notice.classList.toggle("near-heart", beside);
    if (!beside) return;
    const margin = 12;
    const left = Math.max(margin, Math.min(rect.right - notice.offsetWidth, width - notice.offsetWidth - margin));
    const above = rect.top - notice.offsetHeight - 8;
    const top = above >= margin ? above : rect.bottom + 8;
    notice.style.setProperty("--notice-left", left + "px");
    notice.style.setProperty("--notice-top", top + "px");
  }
  place();
  window.addEventListener("scroll", place, { passive: true, capture: true, signal: events.signal });
  window.addEventListener("resize", place, { passive: true, signal: events.signal });
  // The floating notice is outside the card in the DOM. Keep its primary
  // action next to the heart in the keyboard flow as well.
  const open = notice.querySelector(".quick-file-open");
  trigger.addEventListener("keydown", event => {
    if (event.key === "Tab" && !event.shiftKey) {
      event.preventDefault();
      open.focus({ preventScroll: true });
    }
  }, { signal: events.signal });
  open.addEventListener("keydown", event => {
    if (event.key === "Tab" && event.shiftKey) {
      event.preventDefault();
      trigger.focus({ preventScroll: true });
    }
  }, { signal: events.signal });
}

function openFolderPicker(state) {
  const { id, name, t, api, notify, userId, getUserId, notice } = state;
  if (state !== current || state.dialog?.open) return;
  if (getUserId() !== userId) {
    clearFavoriteFolderAction();
    return;
  }
  const dialog = document.createElement("dialog");
  state.dialog = dialog;
  dialog.className = "quick-file-dialog";
  dialog.setAttribute("aria-labelledby", "quick-file-title");
  dialog.innerHTML = `<form>
    <header><h2 id="quick-file-title">${t("加入素材夹", "Add to folder")}</h2>
      <button class="quick-file-dismiss" type="button" aria-label="${t("关闭", "Close")}">×</button></header>
    <p class="quick-file-image"></p>
    <label hidden>${t("选择素材夹", "Choose a folder")}<select name="folder"></select></label>
    <label hidden>${t("新素材夹名称", "New folder name")}<input name="folderName" maxlength="60" autocomplete="off"></label>
    <p class="quick-file-status" role="status"></p>
    <footer><button type="button" class="btn light" data-cancel>${t("取消", "Cancel")}</button>
      <button type="submit" class="btn dark"></button></footer>
  </form>`;
  const form = dialog.querySelector("form");
  const { folder: select, folderName: input } = form.elements;
  const submit = form.querySelector('[type="submit"]');
  const status = form.querySelector('[role="status"]');
  const itemName = form.querySelector(".quick-file-image");
  itemName.hidden = !name;
  itemName.textContent = name || "";
  const headers = { "X-Moodisle-Folder-Owner": String(userId) };
  let loaded = false;
  let busy = false;
  const isOpen = () => current === state && state.dialog === dialog && dialog.open;
  function syncForm() {
    const newFolder = loaded && select.value === "";
    input.parentElement.hidden = !newFolder;
    input.required = newFolder;
    input.disabled = busy || !newFolder;
    select.disabled = busy;
    submit.disabled = busy || (loaded && !newFolder && select.selectedOptions[0]?.disabled);
    submit.textContent = loaded
      ? (newFolder ? t("创建并加入", "Create and add") : t("加入素材夹", "Add to folder"))
      : t("重试", "Retry");
  }
  async function load() {
    busy = true;
    syncForm();
    status.textContent = t("正在读取素材夹…", "Loading folders…");
    try {
      const data = await api("/api/folders?item=" + encodeURIComponent(id), { headers });
      if (!isOpen()) return;
      const available = data.items.filter((folder) => !folder.contains_item);
      for (const folder of data.items) {
        const label = folder.contains_item ? folder.name + t("（已加入）", " (already added)") : folder.name;
        const option = new Option(label, folder.id);
        option.disabled = folder.contains_item;
        select.add(option);
      }
      select.add(new Option(t("＋ 新建素材夹", "＋ Create a folder"), ""));
      select.value = available[0]?.id || "";
      select.parentElement.hidden = data.items.length === 0;
      loaded = true;
      status.textContent = "";
    } catch (error) {
      if (isOpen()) status.textContent = error.message;
    } finally {
      if (isOpen()) {
        busy = false;
        syncForm();
      }
    }
  }
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (!isOpen() || busy) return;
    if (getUserId() !== userId) {
      clearFavoriteFolderAction();
      return;
    }
    if (!loaded) return load();
    const folderId = select.value;
    const folderName = folderId ? select.selectedOptions[0].textContent : input.value.trim();
    if (!folderName) {
      input.setCustomValidity(t("请输入素材夹名称", "Enter a folder name"));
      input.reportValidity();
      return;
    }
    busy = true;
    syncForm();
    status.textContent = t("正在加入…", "Adding…");
    try {
      await api(folderId ? "/api/folders/" + encodeURIComponent(folderId) + "/items" : "/api/folders", {
        method: "POST", headers, body: folderId ? { id } : { name: folderName, item: id },
      });
      if (current !== state || getUserId() !== userId) return;
      const restoreFocus = isOpen();
      clearFavoriteFolderAction(id);
      if (restoreFocus && state.trigger?.isConnected) state.trigger.focus({ preventScroll: true });
      notify(t("已加入「", "Added to “") + folderName + t("」", "”"));
    } catch (error) {
      if (isOpen()) status.textContent = error.message;
    } finally {
      if (isOpen()) {
        busy = false;
        syncForm();
      }
    }
  };
  input.oninput = () => input.setCustomValidity("");
  select.onchange = () => {
    status.textContent = "";
    syncForm();
    if (!select.value) input.focus();
  };
  dialog.onclose = () => {
    dialog.remove();
    if (state.dialog === dialog) state.dialog = null;
    if (current === state && !state.dialog) notice.querySelector(".quick-file-open").focus({ preventScroll: true });
  };
  form.querySelector(".quick-file-dismiss").onclick = form.querySelector("[data-cancel]").onclick = () => dialog.close();
  document.body.append(dialog);
  dialog.showModal();
  load();
}
