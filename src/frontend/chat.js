"use strict";

const select = (id) => document.getElementById(id);
const csrf = document.querySelector('meta[name="chat-csrf"]').content;
const thread = select("thread");
const historyList = select("history");
const statusLine = select("status");
const titles = select("title");
const promptBox = select("prompt");
const alias = select("alias");
const busy = new Set(["active", "queued", "preparing", "running", "stopping"]);
let conversation = null;
let currentTurn = null;
let nextHistory = null;
let catalog = null;
let submitting = false;
let pending = null;
let readVersion = 0;
let activeStream = null;
let searchDraft = null;
let approvedPreview = null;
let searchReceipt = null;
let cancellingSearch = false;
const searchToggle = select("web-search");
searchToggle.checked = localStorage.getItem("fios-web-search") !== "off";
searchToggle.addEventListener("change", () => {
  localStorage.setItem("fios-web-search", searchToggle.checked ? "on" : "off");
  controls();
});

async function api(action, data = null, suffix = "") {
  const response = await fetch("/api/v1/chat/" + action + suffix, data === null ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Chat-CSRF": csrf },
    body: JSON.stringify(data),
  });
  if (!response.ok) {
    const problem = await response.json();
    throw new Error(problem.reason);
  }
  return response.json();
}

function report(error) {
  const messages = {
    quota: "A storage or search allowance was reached.",
    invalid_query: "Use a plain search query without routing commands.",
    search_unavailable: "Web search is unavailable.",
    search_busy: "Web search is busy.",
    search_stale: "Search settings changed. Preview the query again.",
    ledger_changed: "The service was restored. Reopen the conversation before retrying.",
    conversation_changed: "This conversation has changed. Reopen it before sending.",
    unqualified: "This model is unavailable.",
    too_large: "This message exceeds the size limit.",
  };
  statusLine.textContent = messages[error.message] ?? "Chat is temporarily unavailable.";
}

function controls() {
  select("large-moe-limits").hidden = alias.value !== "large-moe";
  select("inventory").disabled = alias.value !== "general-chat";
  const searchAvailable = catalog?.aliases[alias.value]?.search === true;
  const useSearch = searchAvailable && searchToggle.checked && !(alias.value === "general-chat" && select("inventory").checked);
  const searchInProgress = Boolean(searchDraft || searchReceipt);
  select("search-option").hidden = !searchAvailable;
  alias.disabled = searchInProgress;
  searchToggle.disabled = searchInProgress;
  promptBox.disabled = searchInProgress;
  select("send").textContent = useSearch ? "Review web search" : "Send";
  select("send").disabled = submitting || Boolean(searchDraft || searchReceipt) || busy.has(currentTurn?.state) ||
    !catalog?.aliases[alias.value]?.available;
  select("stop").disabled = submitting || !busy.has(currentTurn?.state) || currentTurn?.state === "stopping";
  if (searchReceipt) select("stop").disabled = cancellingSearch;
  select("delete").disabled = submitting || conversation === null;
}

async function loadCatalog() {
  catalog = await api("catalog");
  const labels = {
    "general-chat": "General chat", coding: "Coding", "paired-coding": "Paired Studio coding",
    "large-moe": "Large MoE · both Studios",
  };
  const reasons = { unqualified: "unavailable", occupied: "busy", waiting_capacity: "waiting for capacity" };
  for (const option of alias.options) {
    const model = catalog.aliases[option.value];
    option.disabled = !model?.available;
    option.textContent = labels[option.value] + (reasons[model?.reason] ? " · " + reasons[model?.reason] : "");
  }
  if (alias.selectedOptions[0]?.disabled && alias.value !== "large-moe") {
    const available = Array.from(alias.options).find((item) => !item.disabled);
    if (available) alias.value = available.value;
  }
  controls();
}

async function loadHistory(before = null) {
  const data = await api("history", null, before ? "?before=" + before : "");
  if (!before) historyList.replaceChildren();
  for (const item of data.conversations) {
    const entry = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = item.title;
    button.addEventListener("click", () => openConversation(item.id).catch(report));
    entry.append(button);
    historyList.append(entry);
  }
  nextHistory = data.next;
  select("more").hidden = !nextHistory;
}

async function readThread(id = conversation) {
  if (!id) return;
  const revision = ++readVersion;
  const data = await api("conversation", null, "/" + id);
  if (conversation !== id || revision !== readVersion) return;
  const wasBusy = busy.has(currentTurn?.state);
  titles.textContent = data.title;
  thread.replaceChildren();
  for (const turn of data.turns) {
    for (const [label, value] of [["You", turn.prompt], ["fios", turn.answer]]) {
      if (!value) continue;
      const entry = document.createElement("article");
      entry.dataset.job = turn.job;
      if (label === "fios" && ["completed", "succeeded"].includes(turn.state)) {
        entry.dataset.publication = "approved";
      }
      const name = document.createElement("strong");
      const text = document.createElement("pre");
      name.textContent = label;
      text.textContent = value;
      entry.append(name, text);
      if (label === "fios" && turn.sources?.length) {
        const evidence = document.createElement("ul");
        evidence.setAttribute("aria-label", "Search excerpts");
        for (const source of turn.sources) {
          const item = document.createElement("li");
          const link = document.createElement("a");
          link.href = source.url;
          link.rel = "noreferrer noopener";
          link.target = "_blank";
          link.textContent = "[" + source.id + "] " + source.title;
          const dates = " · Retrieved " + source.retrieved +
            (source.published ? " · Published " + source.published : "");
          const attribution = source.provider ? " · " + source.provider + " · " + source.license : "";
          const disclosure = document.createElement("details");
          const summary = document.createElement("summary");
          const excerpt = document.createElement("blockquote");
          summary.textContent = "Read excerpt";
          excerpt.textContent = source.excerpt;
          disclosure.append(summary, excerpt);
          item.append(link, document.createTextNode(dates + attribution), disclosure);
          evidence.append(item);
        }
        entry.append(evidence);
      }
      if (["completed", "succeeded"].includes(turn.state)) {
        const check = document.createElement("input");
        check.type = "checkbox";
        check.dataset.side = label === "You" ? "user" : "assistant";
        const caption = document.createElement("label");
        caption.append(check, " Select " + label + " message for Project");
        entry.append(caption);
      }
      thread.append(entry);
    }
  }
  currentTurn = data.turns.at(-1) ?? null;
  if (currentTurn) {
    const states = { active: "Waiting for a worker", preparing: "Preparing model",
      running: "Generating", stopping: "Stopping", cancelled: "Stopped", denied: "Withheld",
      failed: "Interrupted", expired: "Expired", interrupted: "Interrupted",
      completed: "Completed", succeeded: "Completed" };
    const display = states[currentTurn.state] ?? "Waiting";
    const revisionText = currentTurn.revision ? " · " + currentTurn.revision.slice(0, 12) : "";
    const usage = ["input", "output"].map((name) => {
      const count = currentTurn.usage?.[name];
      return name + " " + (count?.value ?? "unknown");
    }).join(" · ");
    statusLine.textContent = display + revisionText +
      (currentTurn.usage ? " · " + usage : "");
  }
  controls();
  if (wasBusy && !busy.has(currentTurn?.state)) await loadHistory();
}

async function streamTurn(id, job) {
  const controller = new AbortController();
  activeStream = controller;
  let sequence = 0;
  let buffer = "";
  try {
    const response = await fetch("/api/v1/chat/stream/" + id + "/" + job,
      { signal: controller.signal });
    if (!response.ok || !response.body) throw new Error("stream_unavailable");
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        const event = JSON.parse(line);
        if (event.job !== job || event.sequence !== ++sequence) throw new Error("invalid_stream");
        if (conversation !== id || currentTurn?.job !== job || controller.signal.aborted) return;
        if (event.type === "state" && event.state === "running") {
          statusLine.textContent = "Generating";
        } else if (event.type === "text") {
          let answer = select("incoming-answer");
          if (!answer) {
            answer = document.createElement("pre");
            answer.id = "incoming-answer";
            thread.append(answer);
          }
          answer.append(document.createTextNode(event.text));
        }
      }
    }
    if (conversation === id) await readThread(id);
  } catch (error) {
    if (!controller.signal.aborted) report(error);
  } finally {
    if (activeStream === controller) activeStream = null;
  }
}

async function openConversation(id) {
  if (submitting || searchReceipt) return;
  ++readVersion;
  activeStream?.abort();
  activeStream = null;
  conversation = id;
  currentTurn = null;
  pending = null;
  searchDraft = null;
  approvedPreview = null;
  select("search-preview").hidden = true;
  thread.replaceChildren();
  statusLine.textContent = "";
  titles.textContent = "New conversation";
  controls();
  if (id) await readThread(id);
}

function key() {
  return crypto.randomUUID().replaceAll("-", "");
}

select("composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (select("send").disabled) return;
  submitting = true;
  controls();
  try {
    if (!pending) pending = { createKey: key(), key: key(), prompt: promptBox.value,
      alias: alias.value, inventory: alias.value === "general-chat" && select("inventory").checked,
      incarnation: catalog.incarnation, parent: currentTurn?.job ?? null };
    if (!conversation) {
      const created = await api("create", { key: pending.createKey });
      conversation = created.id;
    }
    const { key: requestKey, prompt, alias: selectedModel, incarnation, parent, inventory } = pending;
    if (searchToggle.checked && catalog.aliases[selectedModel]?.search && !inventory) {
      approvedPreview = null;
      searchDraft = { id: conversation, key: requestKey, prompt, alias: selectedModel, incarnation, parent };
      select("search-query").value = Array.from(prompt.replace(/\s+/g, " ").trim()).slice(0, 128).join("");
      select("search-recipient").textContent = "";
      select("search-confirm").textContent = "Preview query";
      select("search-preview").hidden = false;
      select("search-query").focus();
      pending = null;
      return;
    }
    const turn = await api("submit", { id: conversation, key: requestKey, prompt,
      alias: selectedModel, incarnation, parent, inventory });
    currentTurn = { job: turn.job, state: "active" };
    pending = null;
    promptBox.value = "";
    await readThread();
    if (busy.has(currentTurn?.state)) streamTurn(conversation, turn.job);
    await loadHistory();
  } catch (error) {
    if (["quota", "ledger_changed", "conversation_changed", "unqualified", "too_large"].includes(error.message)) {
      pending = null;
    }
    report(error);
  } finally {
    submitting = false;
    controls();
  }
});

select("search-query").addEventListener("input", () => {
  approvedPreview = null;
  select("search-confirm").textContent = "Preview query";
  select("search-recipient").textContent = "";
});

select("search-decline").addEventListener("click", () => {
  searchDraft = null;
  approvedPreview = null;
  select("search-preview").hidden = true;
  select("send").focus();
  controls();
});

select("search-preview").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!searchDraft || submitting) return;
  submitting = true;
  select("search-confirm").disabled = true;
  select("search-query").disabled = true;
  select("search-decline").disabled = true;
  try {
    const query = select("search-query").value;
    if (!approvedPreview) {
      searchDraft.key = key();
      approvedPreview = await api("search-preview", { ...searchDraft, query });
      select("search-recipient").textContent =
        "Send “" + approvedPreview.query + "” to " + approvedPreview.recipients.join(", ") + "?";
      select("search-confirm").textContent = "Confirm and search";
      return;
    }
    searchReceipt = { id: conversation, receipt: approvedPreview.id };
    sessionStorage.setItem("fios-search-receipt", JSON.stringify(searchReceipt));
    searchDraft = null;
    approvedPreview = null;
    select("search-preview").hidden = true;
    promptBox.value = "";
    statusLine.textContent = "Searching";
    await api("search-confirm", searchReceipt);
  } catch (error) {
    report(error);
  } finally {
    submitting = false;
    select("search-confirm").disabled = false;
    select("search-query").disabled = false;
    select("search-decline").disabled = false;
    controls();
  }
});

async function showSearch(result) {
  if (!searchReceipt) return;
  const states = { claimed: "Searching", answering: "Generating a cited answer",
    cancelled: "Stopped", empty: "No usable search excerpts", unavailable: "Search unavailable",
    quota: "Search allowance reached", expired: "Search confirmation expired", stale: "Search confirmation is no longer valid",
    previewed: "Search was not confirmed", indeterminate: "Search delivery is unknown",
    withheld: "Search answer withheld", published: "Search answer ready" };

  if (!["claimed", "answering"].includes(result.state)) {
    searchReceipt = null;
    cancellingSearch = false;
    sessionStorage.removeItem("fios-search-receipt");
    if (result.state === "published") {
      await readThread();
      await loadHistory();
    }
  }
  statusLine.textContent = states[result.state] ?? "Waiting for search";
  controls();
}

select("stop").addEventListener("click", async () => {
  try {
    if (searchReceipt) {
      cancellingSearch = true;
      controls();
      try {
        await showSearch(await api("search-cancel", searchReceipt));
      } catch {
        statusLine.textContent = "Waiting for cancellation confirmation";
      }
      return;
    }
    await api("stop", { job: currentTurn.job });
    activeStream?.abort();
    activeStream = null;
    await readThread();
  } catch (error) { report(error); }
});

select("delete").addEventListener("click", async () => {
  if (!conversation || !confirm('Delete "' + titles.textContent + '"?')) return;
  try {
    await api("delete", { id: conversation });
    await openConversation(null);
    await loadHistory();
  } catch (error) { report(error); }
});

select("new").addEventListener("click", () => openConversation(null).catch(report));
select("more").addEventListener("click", () => loadHistory(nextHistory).catch(report));
alias.addEventListener("change", controls);
select("inventory").addEventListener("change", controls);

const recovered = JSON.parse(sessionStorage.getItem("fios-search-receipt") || "null");
if (recovered) {
  searchReceipt = recovered;
  conversation = recovered.id;
}

async function refresh() {
  try {
    if (searchReceipt && !submitting) {
      const status = await api(cancellingSearch ? "search-cancel" : "search-status", searchReceipt);
      await showSearch(status);
    }
    await loadCatalog();
    if (!searchReceipt && !submitting && !activeStream && busy.has(currentTurn?.state)) await readThread();
  } catch (error) { report(error); }
  setTimeout(refresh, 1000);
}

loadHistory().catch(report);
refresh();


let copyCursor = null;

async function loadCopyProjects(before) {
  const page = await api("project-list", { before });
  const destination = select("copy-destination");
  if (!before) destination.replaceChildren();
  for (const project of page.items) {
    const option = document.createElement("option");
    option.value = project.id;
    option.textContent = project.title;
    destination.append(option);
  }
  copyCursor = page.next;
  select("copy-more").hidden = !copyCursor;
}

select("copy-project").addEventListener("toggle", () => {
  if (select("copy-project").open) loadCopyProjects(null).catch(report);
});
select("copy-more").addEventListener("click", () => loadCopyProjects(copyCursor).catch(report));
select("copy-preview").addEventListener("click", async () => {
  const review = select("copy-review");
  review.replaceChildren();
  const destination = select("copy-destination");
  const data = {
    project: destination.value,
    conversation,
    selection: Array.from(thread.querySelectorAll("input[data-side]:checked"),
      (item) => ({ job: item.closest("article").dataset.job, side: item.dataset.side })),
  };
  if (!data.project || !data.conversation || !data.selection.length) {
    review.textContent = "Choose a Project and at least one completed message.";
    return;
  }
  try {
    const result = await api("project-copy-preview", data);
    if (conversation !== data.conversation || destination.value !== data.project) return;
    const heading = document.createElement("p");
    heading.textContent = "Copy to " + destination.selectedOptions[0].textContent + " as private notes";
    review.append(heading);
    for (const item of result.messages) {
      const text = document.createElement("pre");
      text.textContent = item.text;
      review.append(text);
    }
    const confirm = document.createElement("button");
    confirm.type = "button";
    confirm.textContent = "Confirm copy";
    const envelope = { ...data, preview: result.preview, key: crypto.randomUUID() };
    confirm.addEventListener("click", async () => {
      if (conversation !== envelope.conversation || destination.value !== envelope.project) {
        review.textContent = "Preview the selection again.";
        return;
      }
      confirm.disabled = true;
      try {
        await api("project-copy-chat", envelope);
        const link = document.createElement("a");
        link.href = "/projects#" + envelope.project;
        link.textContent = "Open destination Project";
        review.replaceChildren(link);
        link.focus();
      } catch (error) {
        report(error);
        confirm.disabled = false;
      }
    });
    review.append(confirm);
    confirm.focus();
  } catch (error) {
    report(error);
  }
});

const source = /^#([0-9a-f]{32})$/.exec(location.hash);
if (source) openConversation(source[1]).catch(report);
