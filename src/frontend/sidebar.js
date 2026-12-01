"use strict";

// Each workspace uses the same owner-scoped lists. Expanding a folder only reads
// its children. Creating a conversation is a separate, explicit action.
window.fiosSidebar = (() => {
  const get = id => document.getElementById(id);
  const csrf = document.querySelector('meta[name="chat-csrf"]').content;
  const trees = new Map();
  const openFolders = new Set((sessionStorage.getItem("fios-open-folders") || "").split(",").filter(Boolean));
  const pinKey = "fios-pinned-chats";
  const chatId = /^[a-f0-9]{32}$/;
  const historyStatus = get("sidebar-history-status");
  const actionStatus = get("sidebar-action-status");
  const recentList = get("history");
  const pinnedList = get("pinned-chats");
  const pinnedStatus = get("sidebar-pinned-status");
  const pinnedEntries = new Map();

  function readPins() {
    try {
      const pins = JSON.parse(localStorage.getItem(pinKey) || "{}");
      return new Map(Object.entries(pins).filter(([id, project]) =>
        chatId.test(id) && (project === null || (typeof project === "string" && chatId.test(project)))));
    } catch {
      return new Map();
    }
  }

  function setPin(id, project, pinned) {
    const pins = readPins();
    if (pinned) pins.set(id, project);
    else pins.delete(id);
    localStorage.setItem(pinKey, JSON.stringify(Object.fromEntries(pins)));
  }

  // A folder and its active chat can open together. Retry read-only requests when
  // the bounded bridge explicitly reports contention. A write always runs once.
  async function readResponse(url, options) {
    for (const delay of [0, 120, 300, 650]) {
      if (delay) await new Promise(resolve => setTimeout(resolve, delay));
      const response = await fetch(url, options);
      if (response.status !== 503 || delay === 650) return response;
      const problem = await response.clone().json().catch(() => ({}));
      if (problem.reason !== "busy") return response;
    }
  }

  let listReads = Promise.resolve();
  async function request(action, data) {
    const url = "/api/v1/chat/" + action;
    const options = data === undefined ? {} : {
      method: "POST", headers: {"Content-Type": "application/json", "X-Chat-CSRF": csrf},
      body: JSON.stringify(data)
    };
    const read = action === "project-list" || action === "project-chats" || (action.startsWith("history") || action.startsWith("archived"));
    let response;
    if (read) {
      const next = listReads.then(() => readResponse(url, options));
      listReads = next.then(() => {}, () => {});
      response = await next;
    } else response = await fetch(url, options);
    if (!response.ok) throw new Error("Request unavailable");
    return response.json();
  }

  function button(label, click) {
    const node = document.createElement("button");
    node.type = "button";
    node.textContent = label;
    if (click) node.addEventListener("click", click);
    return node;
  }

  function openChat(id) {
    if (document.dispatchEvent(new CustomEvent("fios-open-chat", {cancelable: true, detail: id}))) {
      location.assign("/chat#" + id);
    }
  }

  function updatePinRow(row, pinned) {
    const pin = row.querySelector(".chat-row-action.action-pin");
    pin.title = pinned ? "Unpin chat" : "Pin chat";
    pin.setAttribute("aria-pressed", String(pinned));
    row.querySelector(".chat-row-menu .action-pin").textContent = pinned ? "Unpin" : "Pin";
    if (row.parentElement === recentList) row.hidden = pinnedEntries.has(row.dataset.chatId);
  }

  function renderPinned() {
    const entries = [...pinnedEntries.values()].sort((a, b) =>
      b.chat.activity - a.chat.activity || b.chat.id.localeCompare(a.chat.id));
    pinnedList.replaceChildren(...entries.flatMap(({chat, project}) =>
      chatRows({conversations: [chat]}, {project, shortcut: true})));
    get("pinned-section").hidden = !entries.length && pinnedStatus.hidden;
    const pins = readPins();
    for (const row of document.querySelectorAll(".chat-row:not(.archived-chat-row)")) {
      updatePinRow(row, pins.has(row.dataset.chatId));
    }
  }

  function toggleChatPin(chat, project, row, control) {
    const pinned = readPins().get(chat.id) !== project;
    try {
      setPin(chat.id, project, pinned);
    } catch {
      actionStatus.textContent = "Couldn’t save this pin in your browser.";
      actionStatus.hidden = false;
      return;
    }
    actionStatus.hidden = true;
    if (pinned) pinnedEntries.set(chat.id, {chat, project});
    else pinnedEntries.delete(chat.id);
    renderPinned();
    if (row.isConnected && !row.hidden) {
      control.focus({preventScroll: true});
      return;
    }
    const rows = document.querySelectorAll('.chat-row[data-chat-id="' + CSS.escape(chat.id) + '"]');
    const visible = [...rows].find(candidate => candidate.getClientRects().length);
    (visible?.querySelector(control.classList.contains("action-pin") ? ".action-pin" : ".chat-row-menu-trigger")
      || recentList.querySelector("li:not([hidden]) button") || document.querySelector(".new-chat"))
      .focus({preventScroll: true});
  }

  function chatRows(data, {project = null, archived = false, shortcut = false} = {}) {
    const pins = archived ? new Map() : readPins();
    return data.conversations.map(chat => {
      const li = document.createElement("li");
      li.className = "chat-row";
      li.dataset.chatId = chat.id;
      li.append(button(chat.title, () => openChat(chat.id)));
      li.classList.toggle("archived-chat-row", archived);
      const menu = document.createElement("div");
      menu.id = "chat-actions-" + (archived ? "archived-" : shortcut ? "pinned-" : "") + chat.id;
      menu.className = "chat-row-menu";
      menu.setAttribute("popover", "auto");
      menu.setAttribute("role", "group");
      menu.setAttribute("aria-label", "Chat actions");
      const trigger = button("…");
      trigger.className = "chat-row-action chat-row-menu-trigger";
      trigger.title = "Chat actions";
      trigger.setAttribute("aria-label", "Chat actions for " + chat.title);
      trigger.setAttribute("popovertarget", menu.id);
      menu.addEventListener("beforetoggle", event => {
        if (event.newState !== "open") return;
        const rect = trigger.getBoundingClientRect();
        const above = rect.bottom + (archived ? 104 : 144) > window.innerHeight;
        menu.style.setProperty("--menu-x", rect.right + "px");
        menu.style.top = above ? "auto" : (rect.bottom + 4) + "px";
        menu.style.bottom = above ? (window.innerHeight - rect.top + 4) + "px" : "auto";
      });
      if (!archived) {
        const pin = button("", () => toggleChatPin(chat, project, li, pin));
        pin.className = "chat-row-action action-pin";
        pin.setAttribute("aria-label", "Pin " + chat.title);
        li.append(pin);
        const pinAction = button("", () => {
          menu.hidePopover();
          trigger.focus({preventScroll: true});
          toggleChatPin(chat, project, li, trigger);
        });
        pinAction.className = "action-pin";
        menu.append(pinAction);
      }
      for (const [operation, label] of [archived ? ["unarchive", "Restore"] : ["archive", "Archive"], ["delete", "Delete"]]) {
        const control = button(label, async () => {
          menu.hidePopover();
          trigger.focus({preventScroll: true});
          if (operation === "delete" && !confirm('Delete "' + chat.title + '"?')) return;
          for (const item of li.querySelectorAll("button")) item.disabled = true;
          actionStatus.hidden = true;
          try {
            await request(operation, {id: chat.id});
            if (operation !== "unarchive" && readPins().has(chat.id)) {
              try { setPin(chat.id, project, false); } catch { /* The server operation already succeeded. */ }
            }
            if (operation === "delete" && ["/chat", "/"].includes(location.pathname) && location.hash === "#" + chat.id) {
              location.replace("/chat");
              return;
            }
            const list = li.parentElement;
            await refreshChats();
            (list?.querySelector("button") || get("sidebar-archive").querySelector("summary")).focus();
          } catch {
            actionStatus.textContent = "Couldn’t " + label.toLowerCase() + " this chat. Try again.";
            actionStatus.hidden = false;
          } finally {
            for (const item of li.querySelectorAll("button")) item.disabled = false;
          }
        });
        control.className = "action-" + operation;
        menu.append(control);
      }
      li.append(trigger, menu);
      if (!archived) updatePinRow(li, pins.get(chat.id) === project);
      return li;
    });
  }

  function dismissChatMenu() {
    document.querySelector(".chat-row-menu:popover-open")?.hidePopover();
  }
  document.querySelector(".workspace-history").addEventListener("scroll", dismissChatMenu);
  window.addEventListener("resize", dismissChatMenu);

  function readActiveChats(project, before) {
    return project === null
      ? request("history" + (before ? "?before=" + encodeURIComponent(before) : ""))
      : request("project-chats", {project, before});
  }

  let pinVersion = 0;
  async function refreshPinned() {
    const current = ++pinVersion;
    const savedPins = readPins();
    const scopes = new Map();
    for (const [id, project] of savedPins) {
      if (!scopes.has(project)) scopes.set(project, new Set());
      scopes.get(project).add(id);
    }
    // Resolve shortcuts from owner-scoped active history, including closed
    // Project folders and conversations outside the first page of Recents.
    const results = await Promise.allSettled([...scopes].map(async ([project, missing]) => {
      const entries = [];
      const visited = new Set();
      let before = null;
      while (missing.size && !visited.has(before) && current === pinVersion) {
        visited.add(before);
        const page = await readActiveChats(project, before);
        for (const chat of page.conversations) {
          if (missing.delete(chat.id)) entries.push({chat, project});
        }
        before = page.next;
        if (!before) break;
      }
      return entries;
    }));
    if (current !== pinVersion) return;
    const pins = readPins();
    for (const [id, {project}] of pinnedEntries) {
      if (pins.get(id) !== project || savedPins.has(id)) pinnedEntries.delete(id);
    }
    for (const result of results) {
      if (result.status !== "fulfilled") continue;
      for (const entry of result.value) {
        if (pins.get(entry.chat.id) === entry.project) pinnedEntries.set(entry.chat.id, entry);
      }
    }
    pinnedStatus.hidden = !results.some(result => result.status === "rejected");
    pinnedStatus.textContent = pinnedStatus.hidden ? "" : "Couldn’t load some pinned chats.";
    renderPinned();
  }

  // Discard stale responses after a navigation, deletion or refreshed first page.
  function pager(list, more, status, read, rows) {
    let cursor = null;
    let version = 0;
    async function load(append = false) {
      const current = ++version;
      more.disabled = true;
      try {
        const data = await read(append ? cursor : null);
        if (current !== version || !list.isConnected) return;
        if (!append) list.replaceChildren();
        list.append(...rows(data));
        cursor = data.next;
        more.hidden = !cursor;
        status.hidden = true;
      } catch {
        if (current !== version) return;
        status.textContent = "Couldn’t load " + list.getAttribute("aria-label").toLowerCase() + ".";
        status.hidden = false;
      } finally {
        if (current === version) more.disabled = false;
      }
    }
    more.addEventListener("click", () => load(true));
    return load;
  }

  function projectRow(project) {
    const li = document.createElement("li");
    const folder = document.createElement("details");
    const name = document.createElement("summary");
    name.textContent = project.title;
    name.title = project.title;
    const children = document.createElement("div");
    children.className = "project-children";
    const start = button("New Chat", async () => {
      start.disabled = true;
      try {
        const result = await request("create", {key: crypto.randomUUID(), project: project.id});
        openChat(result.id);
      } catch {
        status.textContent = "Couldn’t start a Project chat.";
        status.hidden = false;
      } finally { start.disabled = false; }
    });
    const list = document.createElement("ul");
    list.setAttribute("aria-label", "Project chats");
    const more = button("More chats");
    const status = document.createElement("p");
    more.hidden = status.hidden = true;
    const library = document.createElement("a");
    library.href = "/projects#" + project.id;
    library.textContent = "Open Project";
    children.append(list, more, start, library, status);
    folder.append(name, children);
    li.append(folder);
    const load = pager(list, more, status, before => readActiveChats(project.id, before),
      data => chatRows(data, {project: project.id}));
    trees.set(project.id, {folder, load});
    folder.addEventListener("toggle", () => {
      if (!folder.isConnected) return;
      if (folder.open) {
        openFolders.add(project.id);
        load();
      } else openFolders.delete(project.id);
      sessionStorage.setItem("fios-open-folders", [...openFolders].join(","));
    });
    folder.open = openFolders.has(project.id);
    return li;
  }

  const recents = pager(recentList, get("more"), historyStatus, before => readActiveChats(null, before), data =>
    chatRows(data).map(row => {
      row.hidden = pinnedEntries.has(row.dataset.chatId);
      return row;
    }));
  const archive = get("sidebar-archive");
  const archived = pager(get("archived-chats"), get("archived-more"), get("archived-status"),
    before => request("archived" + (before ? "?before=" + encodeURIComponent(before) : "")),
    data => chatRows(data, {archived: true}));
  archive.addEventListener("toggle", () => { if (archive.open) archived(); });
  const projects = pager(get("chat-projects"), get("chat-projects-more"), get("sidebar-project-status"),
    before => request("project-list", {before}), data => data.items.map(projectRow));
  function refreshChats() {
    const loads = [recents(), refreshPinned(), archive.open && archived()];
    for (const {folder, load} of trees.values()) if (folder.open && folder.isConnected) loads.push(load());
    return Promise.all(loads);
  }
  window.addEventListener("storage", event => { if (event.key === pinKey) refreshChats(); });
  function refreshProjects() {
    trees.clear();
    return projects();
  }
  const menu = document.querySelector(".shell-menu");
  menu?.addEventListener("click", () => {
    const open = menu.getAttribute("aria-expanded") !== "true";
    menu.setAttribute("aria-expanded", String(open));
    menu.closest(".workspace-sidebar").classList.toggle("menu-open", open);
  });
  const section = get("sidebar-project-toggle");
  section.addEventListener("click", () => {
    const expanded = section.getAttribute("aria-expanded") === "true";
    get("sidebar-folders").hidden = expanded;
    section.setAttribute("aria-expanded", String(!expanded));
  });

  const dialog = get("project-dialog");
  const form = get("create");
  const name = get("new-title");
  const memory = get("new-memory");
  const error = get("new-project-error");
  let pending = null;
  function explainMemory() {
    get("new-memory-help").textContent = memory.value === "default"
      ? "This project can recall relevant exchanges from your other eligible chats. Those chats can also recall exchanges from this project."
      : "Chats in this project can recall each other. Its memory stays inside the project.";
  }
  memory.addEventListener("change", explainMemory);
  get("sidebar-new-project").addEventListener("click", () => {
    explainMemory();
    error.hidden = true;
    dialog.showModal();
    name.focus();
  });
  get("close-project-dialog").addEventListener("click", () => dialog.close());
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    if (submit.disabled || !name.value.trim()) return;
    submit.disabled = true;
    const data = {title: name.value.trim(), memory: memory.value};
    const fingerprint = JSON.stringify(data);
    if (pending?.fingerprint !== fingerprint) pending = {key: crypto.randomUUID(), fingerprint};
    try {
      const result = await request("project-create", {...data, key: pending.key});
      pending = null;
      form.reset();
      openFolders.add(result.id);
      sessionStorage.setItem("fios-open-folders", [...openFolders].join(","));
      dialog.close();
      if (location.pathname === "/projects") refreshProjects();
      location.assign("/projects#" + result.id);
    } catch {
      error.textContent = "Couldn’t create the project. Your choices are still here.";
      error.hidden = false;
    } finally { submit.disabled = false; }
  });
  recents();
  refreshProjects();
  refreshPinned();
  return {refreshChats, refreshProjects, readResponse};
})();
