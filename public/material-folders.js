// Private library controls. All writes use owner-scoped server routes.
export function mountMaterialFolders(root, { api, t, escape, label, mediaCard, go, selectOpt, favorites, standalone = false }) {
  let folders = [], current = null, desiredItem = "", busy = false;
  const path = id => "/api/folders/" + encodeURIComponent(id);
  const publicFavorites = favorites.filter(item => !item.id.startsWith("work-"));
  const titleTag = standalone ? "h1" : "h2", prefix = standalone ? "folder-page-" : "library-folder-";
  root.innerHTML = `<${titleTag}>${t("我的素材夹", "My folders")}</${titleTag}><p>` +
    t("把收藏的公共图片分组，配图时可以只从一个夹里选。素材夹仅自己可见。", "Group your saved public images and choose a folder when illustrating an article. Only you can see your folders.") +
    '</p><fieldset data-folder-controls><div data-folder-picker></div><div data-folder-add></div><div data-folder-editors></div>' +
    '<div data-folder-detail></div></fieldset><p class="wb-feedback" role="status" data-folder-status></p>';
  const controls = root.querySelector("fieldset"), picker = root.querySelector("[data-folder-picker]");
  const add = root.querySelector("[data-folder-add]"), editors = root.querySelector("[data-folder-editors]");
  const detail = root.querySelector("[data-folder-detail]"), status = root.querySelector("[data-folder-status]");
  const cancelEdit = '<button type="button" class="wb-quiet" data-cancel-editor>' + t("取消", "Cancel") + '</button>';

  function draw() {
    picker.replaceChildren();
    add.replaceChildren();
    detail.replaceChildren();
    editors.innerHTML = `<form data-create id="${prefix}create"${current ? " hidden" : ""}><label>${t("新素材夹名称", "New folder name")}` +
      ' <input name="name" required maxlength="60"></label><div class="wb-folder-edit-actions"><button type="submit" class="wb-primary">' +
      t("创建素材夹", "Create folder") + '</button>' + (current ? cancelEdit : '') + '</div></form>';
    if (!current) return;

    picker.innerHTML = '<label>' + t("选择素材夹", "Folder") + ' <select data-select-folder>' +
      folders.map(f => selectOpt(f.id, f.name + " (" + f.count + ")", current.id)).join("") + '</select></label>' +
      '<div class="wb-folder-actions">' +
      go("/match?folder=" + encodeURIComponent(current.id), t("用这个夹配图", "Illustrate with this folder"), "wb-primary") +
      `<button type="button" class="wb-secondary" data-folder-editor="create" aria-expanded="false" aria-controls="${prefix}create">` +
      t("新建素材夹", "New folder") + '</button>' +
      `<button type="button" class="wb-secondary" data-folder-editor="rename" aria-expanded="false" aria-controls="${prefix}rename">` +
      t("管理素材夹", "Manage folder") + '</button></div>';
    editors.insertAdjacentHTML("beforeend", `<form data-rename id="${prefix}rename" hidden><label>` +
      t("素材夹名称", "Folder name") + ' <input name="name" required maxlength="60" value="' + escape(current.name) +
      '"></label><div class="wb-folder-edit-actions"><button class="wb-secondary" type="submit">' + t("保存名称", "Save name") +
      '</button>' + cancelEdit + '<button type="button" class="wb-quiet" data-delete-folder>' + t("删除素材夹", "Delete folder") + '</button></div></form>');

    const contained = new Set(current.items.map(i => i.id));
    const choices = publicFavorites.filter(i => !contained.has(i.id));
    add.innerHTML = choices.length ? '<form data-add><label>' + t("从我的收藏添加", "Add from favorites") + ' <select name="item">' +
      choices.map(i => selectOpt(i.id, label(i), desiredItem)).join("") + '</select></label>' +
      '<button class="wb-secondary" type="submit">' + t("加入这个夹", "Add to folder") + '</button></form>' :
      '<div class="wb-folder-gallery"><p>' + (publicFavorites.length ? t("当前收藏的公共图片都已加入。", "All your saved public images are in this folder.") :
        t("先去图库收藏公共图片，就能加入这个夹。", "Save a public image from the gallery to add it here.")) +
      '</p>' + go("/memes", t("浏览图库", "Browse gallery"), "wb-quiet") + '</div>';
    detail.innerHTML = current.items.length ? '<div class="wb-grid">' + current.items.map(i => mediaCard(i,
      '<button class="wb-remove" type="button" data-unfile="' + escape(i.id) + '">' + t("移出这个夹", "Remove from folder") + '</button>')).join("") + '</div>' :
      '<p class="studio-empty-library">' + t("素材夹还是空的。", "This folder is empty.") + '</p>';
  }

  function toggleEditor(button, focusInput = false) {
    const open = button.getAttribute("aria-expanded") === "false";
    for (const trigger of picker.querySelectorAll("[data-folder-editor]")) {
      const expanded = open && trigger === button;
      trigger.setAttribute("aria-expanded", String(expanded));
      const form = editors.querySelector("#" + trigger.getAttribute("aria-controls"));
      form.hidden = !expanded;
      if (expanded && focusInput) form.elements.namedItem("name").focus();
    }
  }

  async function refresh(preferredId) {
    folders = (await api("/api/folders")).items;
    const id = folders.some(f => f.id === preferredId) ? preferredId : folders[0]?.id;
    current = id ? await api(path(id)) : null;
    draw();
  }
  async function run(action) {
    if (busy) return;
    busy = true;
    controls.disabled = true;
    root.setAttribute("aria-busy", "true");
    status.replaceChildren();
    let focus;
    try { focus = await action(); }
    catch (error) {
      status.textContent = error.message + " ";
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "wb-quiet";
      retry.textContent = t("刷新素材夹", "Refresh folders");
      retry.onclick = () => run(() => refresh(current?.id));
      status.append(retry);
    } finally {
      busy = false;
      controls.disabled = false;
      root.removeAttribute("aria-busy");
      if (focus) root.querySelector(focus)?.focus({preventScroll: true});
    }
  }

  root.onchange = event => {
    if (event.target.matches("[data-select-folder]")) {
      const id = event.target.value;
      run(async () => { current = await api(path(id)); draw(); return "[data-select-folder]"; });
    }
  };
  root.onsubmit = event => {
    event.preventDefault();
    const form = event.target;
    run(async () => {
      if (form.hasAttribute("data-create")) {
        const folder = await api("/api/folders", { method: "POST", body: {name: form.elements.namedItem("name").value} });
        await refresh(folder.id);
        return "[data-select-folder]";
      } else if (form.hasAttribute("data-rename")) {
        await api(path(current.id), { method: "POST", body: {name: form.elements.namedItem("name").value} });
        await refresh(current.id);
        return '[data-folder-editor="rename"]';
      } else if (form.hasAttribute("data-add")) {
        await api(path(current.id) + "/items", { method: "POST", body: {id: form.elements.namedItem("item").value} });
        desiredItem = "";
        await refresh(current.id);
        return add.querySelector("select") ? "[data-add] select" : "[data-select-folder]";
      }
    });
  };
  root.onclick = event => {
    const button = event.target.closest("button");
    if (!button || busy) return;
    if (button.hasAttribute("data-folder-editor")) {
      const touch = event.pointerType === "touch" || event.pointerType === "pen" ||
        (!event.pointerType && event.detail > 0 && matchMedia("(pointer: coarse)").matches);
      if (touch) button.focus({preventScroll: true});
      toggleEditor(button, !touch);
    } else if (button.hasAttribute("data-cancel-editor")) {
      const form = button.closest("form");
      const trigger = picker.querySelector('[aria-controls="' + form.id + '"]');
      form.reset();
      toggleEditor(trigger);
      trigger.focus();
    } else if (button.hasAttribute("data-unfile")) {
      run(async () => {
        await api(path(current.id) + "/items/" + encodeURIComponent(button.dataset.unfile), {method: "DELETE"});
        await refresh(current.id);
        return "[data-add] select";
      });
    } else if (button.hasAttribute("data-delete-folder") &&
        confirm(t("删除这个素材夹？其中的收藏会保留。", "Delete this folder? Its images will stay in your favorites."))) {
      run(async () => {
        await api(path(current.id), {method: "DELETE"});
        await refresh();
        return current ? "[data-select-folder]" : "[data-create] input";
      });
    }
  };
  run(() => refresh());
  return {
    chooseImage(id) {
      desiredItem = id;
      if (!busy) draw();
      root.scrollIntoView({block: "start"});
      const select = root.querySelector("[data-add] select");
      (select || root.querySelector("[data-select-folder], [data-create]:not([hidden]) input"))?.focus({preventScroll: true});
      if (current?.items.some(i => i.id === id)) status.textContent = t("这张图已在当前素材夹中。可以切换到其他素材夹。", "This image is already in this folder. You can choose another folder.");
    },
  };
}
