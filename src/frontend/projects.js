"use strict";

const byId = (id) => document.getElementById(id);
const csrf = document.querySelector('meta[name="chat-csrf"]').content;
const status = byId("status");
let project = null;
let entry = null;
let query = "";
let projectsCursor = null;
let entriesCursor = null;
let revisionsCursor = null;
let mutation = null;
let handout = null;
let writing = null;
let writingRequest = null;
let writingOptions = null;
let codePreview = null;
let codeView = null;

async function api(action, data) {
  const response = await fetch("/api/v1/chat/project-" + action, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Chat-CSRF": csrf },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.reason);
  return result;
}

async function write(action, data) {
  // Retain the key after an ambiguous response so repeating the same edit is safe.
  const fingerprint = JSON.stringify([action, data]);
  if (mutation?.fingerprint !== fingerprint) {
    mutation = { fingerprint, key: crypto.randomUUID() };
  }
  const result = await api(action, { ...data, key: mutation.key });
  mutation = null;
  return result;
}

function problem(error) {
  const messages = {
    conflict: "This item changed. Copy any unsaved text before reopening it.",
    too_large: "The text exceeds the storage limit.",
    quota: "Project storage is full.",
    unknown_project: "This Project is unavailable.",
    unknown_entry: "This entry is unavailable.",
    mode_unqualified: "The model is no longer qualified for this writing mode.",
    context_limit: "Required material is too long for this model. Shorten the brief or choose fewer sources.",
    ledger_changed: "The service was restored. Reopen the Project before retrying.",
    preview_expired: "This preview expired. Preview the test run again before confirming.",
    code_unavailable: "A qualified code service is unavailable.",
    source_changed: "A source revision changed. Reopen the source and preview again.",
  };
  status.textContent = messages[error.message] ?? "The request could not be completed. You can retry.";
}

function click(id, handler) {
  byId(id).addEventListener("click", () => handler().catch(problem));
}

function submit(id, handler) {
  byId(id).addEventListener("submit", async (event) => {
    event.preventDefault();
    const submitter = event.submitter;
    if (submitter) submitter.disabled = true;
    try { await handler(); } catch (error) { problem(error); }
    finally { if (submitter) submitter.disabled = false; }
  });
}

function appendChoice(list, label, handler) {
  const row = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.addEventListener("click", () => handler().catch(problem));
  row.append(button);
  list.append(row);
}

async function loadProjects(before = null, target = null) {
  const page = await api("list", { before });
  const list = byId("projects");
  if (!before) list.replaceChildren();
  for (const item of page.items) appendChoice(list, item.title, () => openProject(item));
  projectsCursor = page.next;
  byId("more-projects").hidden = !page.next;
  if (target) {
    const item = page.items.find(({ id }) => id === target);
    if (item) await openProject(item);
    else if (page.next) await loadProjects(page.next, target);
  }
}

async function openProject(item) {
  project = item;
  location.hash = item.id;
  byId("title").textContent = item.title;
  byId("project-title").value = item.title;
  byId("table-preferences").value = item.settings.preferences;
  byId("workspace").hidden = false;
  byId("query").value = query = "";
  status.textContent = "";
  editEntry(null);
  await loadEntries();
  byId("narration").hidden = item.kind !== "campaign";
  byId("review-draft").hidden = true;
  byId("stop-generation").hidden = true;
  byId("generation-sources").replaceChildren();
  writing = null;
  writingOptions = null;
  if (item.kind === "campaign") await openNarration(item.id);
}

async function loadEntries(before = null) {
  const selected = project.id;
  const term = query;
  const args = { project: selected, before };
  const page = term ? await api("search", { ...args, query: term }) : await api("entries", args);
  if (project?.id !== selected || query !== term) return;
  const list = byId("entries");
  if (!before) list.replaceChildren();
  for (const item of page.items) {
    appendChoice(list, item.session ? "Session " + item.session + " · " + item.title : item.title, async () => {
      const info = await api("read", { project: selected, entry: item.id });
      if (project?.id === selected) editEntry(info);
    });
  }
  entriesCursor = page.next;
  byId("more-entries").hidden = !page.next;
}

function sessionField() {
  const recap = byId("entry-kind").value === "recap";
  byId("session-label").hidden = !recap;
  byId("session").required = recap;
}

function editEntry(item) {
  entry = item;
  handout = null;
  openCodeTools(item).catch(problem);
  byId("handout").hidden = !item;
  byId("handout-status").textContent = "";
  for (const id of ["handout-text", "approve-handout", "player-preview", "withdraw-handout"]) {
    byId(id).hidden = true;
  }
  if (item) recoverApproval().catch(problem);
  updateModes();
  byId("entry-kind").value = item?.kind ?? "note";
  byId("entry-kind").disabled = Boolean(item);
  byId("session").value = item?.session ?? "";
  byId("session").disabled = Boolean(item);
  byId("entry-title").value = item?.title ?? "";
  byId("entry-body").value = item?.body ?? "";
  byId("history").hidden = !item;
  byId("more-revisions").hidden = true;
  byId("revisions").replaceChildren();
  const source = byId("source");
  source.replaceChildren();
  if (item?.source?.conversation) {
    const link = document.createElement("a");
    link.href = "/chat#" + item.source.conversation;
    link.textContent = "Open source chat";
    source.append(link);
  } else if (item?.source) {
    source.textContent = "Source unavailable";
  }
  sessionField();
}

async function loadRevisions(before = null) {
  const selected = entry.id;
  const response = await api("revisions", { project: project.id, entry: selected, before });
  if (entry?.id !== selected) return;
  const list = byId("revisions");
  if (!before) list.replaceChildren();
  for (const revision of response.items) {
    const row = document.createElement("li");
    const title = document.createElement("strong");
    const body = document.createElement("pre");
    title.textContent = revision.title;
    body.textContent = revision.body;
    row.append(title, body);
    list.append(row);
  }
  revisionsCursor = response.next;
  byId("more-revisions").hidden = !response.next;
}

submit("create", async () => {
  const title = byId("new-title").value;
  const kind = byId("new-kind").value;
  const result = await write("create", { title, kind });
  byId("create").reset();
  await loadProjects(null, result.id);
});
submit("settings", async () => {
  const item = project;
  const title = byId("project-title").value;
  const result = await write("rename", { project: item.id, title, version: item.version });
  Object.assign(item, { title, version: result.version });
  if (project === item) byId("title").textContent = title;
  await loadProjects();
});
submit("preferences", async () => {
  const item = project;
  const preferences = byId("table-preferences").value;
  const result = await write("settings", { project: item.id, preferences, version: item.version });
  item.version = result.version;
  item.settings.preferences = preferences;
  status.textContent = "Preferences saved.";
  await loadProjects();
});
submit("search", async () => {
  query = byId("query").value.trim();
  await loadEntries();
});
submit("edit", async () => {
  const selected = project.id;
  const kind = byId("entry-kind").value;
  const result = await write("save", {
    project: selected, entry: entry?.id ?? null, parent: entry?.revision ?? null,
    title: byId("entry-title").value, body: byId("entry-body").value, kind,
    session: kind === "recap" ? byId("session").valueAsNumber : null,
  });
  if (project?.id !== selected) return;
  editEntry(await api("read", { project: selected, entry: result.entry }));
  status.textContent = "Entry saved.";
  await loadEntries();
});
click("delete-project", async () => {
  const item = project;
  if (!confirm("Delete this Project and its notes? Source chats remain in Private chat.")) return;
  await write("delete", { project: item.id, version: item.version });
  if (project === item) {
    project = null;
    entry = null;
    await openCodeTools(null);
    location.hash = "";
    byId("title").textContent = "Choose a Project";
    byId("workspace").hidden = true;
  }
  status.textContent = "Project deleted.";
  await loadProjects();
});
click("history", () => loadRevisions());
click("more-revisions", () => loadRevisions(revisionsCursor));
click("more-projects", () => loadProjects(projectsCursor));
click("more-entries", () => loadEntries(entriesCursor));
click("new-entry", async () => { editEntry(null); byId("entry-title").focus(); });
byId("entry-kind").addEventListener("change", sessionField);
loadProjects(null, /^#([0-9a-f]{32})$/.exec(location.hash)?.[1]).catch(problem);


function codeStorage(view) {
  return `fios.project-test.${view.project}.${view.entry}`;
}

async function openCodeTools(item) {
  const view = project?.kind === "coding" && item?.kind === "source"
    ? { project: project.id, entry: item.id, revision: item.revision }
    : null;
  codeView = view;
  codePreview = null;
  byId("code-tools").hidden = !view;
  for (const id of ["code-review-preview", "code-test-preview", "code-confirm", "code-output", "code-stop", "code-history"]) byId(id).hidden = true;
  byId("code-status").textContent = "";
  byId("code-availability").textContent = "";
  byId("code-run-revision").textContent = "";
  byId("code-findings").replaceChildren();
  if (!view) return;
  const capacity = await api("code-capabilities", { project: view.project });
  if (codeView !== view) return;
  const saved = sessionStorage.getItem(codeStorage(view));
  if (saved) {
    const receipt = JSON.parse(saved);
    if (receipt.job) watchCodeRun(view, receipt).catch(problem);
    else if (receipt.intent?.source_head === view.revision) {
      try {
        const result = await api("code-status", {
          project: view.project, key: receipt.key, incarnation: receipt.incarnation,
        });
        if (codeView !== view) return;
        const job = { project: view.project, job: result.job, incarnation: receipt.incarnation };
        sessionStorage.setItem(codeStorage(view), JSON.stringify(job));
        watchCodeRun(view, job).catch(problem);
      } catch (error) {
        if (error.message !== "unknown_job") throw error;
        if (codeView !== view) return;
        Object.assign(view, { receipt });
        byId("code-status").textContent = "The previous start response was lost. Reopen the preview to retry.";
      }
    }
  }
  const recent = await loadCodeHistory(view);
  if (codeView !== view) return;
  if (!saved && recent?.job) {
    watchCodeRun(view, { project: view.project, job: recent.job, incarnation: recent.incarnation }).catch(problem);
  }
  byId("code-review-language").replaceChildren(...capacity.review.map(language =>
    new Option(language === "python" ? "Python" : "JavaScript", language)));
  byId("code-review-preview").hidden = !capacity.review.length;
  if (!capacity.test.length) {
    byId("code-availability").textContent = capacity.review.length
      ? "Offline test runs are unavailable." : "Code review and offline test runs are unavailable.";
    return;
  }
  byId("code-language").replaceChildren(...capacity.test.map(language =>
    new Option(language === "python" ? "Python" : "JavaScript", language)));
  const tests = [];
  let before = null;
  do {
    const page = await api("entries", { project: view.project, before });
    if (codeView !== view) return;
    for (const candidate of page.items) {
      if (candidate.kind === "source" && candidate.id !== view.entry) tests.push(new Option(candidate.title, candidate.id));
    }
    before = page.next;
  } while (before);
  if (!tests.length) {
    byId("code-availability").textContent = "Save a second source excerpt with your tests.";
    return;
  }
  byId("code-test-entry").replaceChildren(...tests);
  byId("code-test-preview").hidden = false;
}

async function loadCodeHistory(view) {
  const recent = await api("code-recent", { project: view.project, entry: view.entry });
  if (codeView !== view) return null;
  const list = byId("code-history-list");
  list.replaceChildren();
  for (const item of recent.items) {
    const label = (item.action === "review" ? "Review" : "Tests") + " · Source revision " + item.revision;
    appendChoice(list, label, () => watchCodeRun(view, {
      project: view.project, job: item.job, incarnation: recent.incarnation,
    }));
  }
  byId("code-history").hidden = !recent.items.length;
  return recent;
}

async function showCodePreview(view, intent, test) {
  const interrupted = view.receipt;
  const reply = interrupted && JSON.stringify(intent) === JSON.stringify(interrupted.intent)
    ? { ...interrupted, source: entry.body, test: test?.body }
    : await api("code-preview", intent);
  if (view !== codeView) return;
  const review = intent.action === "review";
  codePreview = { intent, incarnation: reply.incarnation, expiry: reply.expiry,
                  preview: reply.preview, key: reply.key ?? crypto.randomUUID() };
  byId("code-confirm-heading").textContent = review ? "Confirm private code review" : "Confirm offline test run";
  byId("code-intent").textContent = review
    ? `Source revision ${intent.source_head}. Static analysis and local model review.`
    : `Source revision ${intent.source_head} and test revision ${intent.test_head}. One offline Studio VM. Tests have 30 seconds.`;
  byId("code-source-preview").textContent = reply.source;
  byId("code-test-source").hidden = review;
  byId("code-test-source-preview").textContent = reply.test ?? "";
  byId("code-start").textContent = review ? "Review code" : "Run tests";
  byId("code-confirm").hidden = false;
  byId("code-start").focus();
}

submit("code-test-preview", async () => {
  const view = codeView;
  if (!view) return;
  const test = await api("read", { project: view.project, entry: byId("code-test-entry").value });
  if (view !== codeView) return;
  const intent = { project: view.project, source: view.entry, source_head: view.revision,
                   test: test.id, test_head: test.revision, language: byId("code-language").value, action: "test" };
  await showCodePreview(view, intent, test);
});

submit("code-review-preview", async () => {
  const view = codeView;
  if (!view) return;
  const intent = { project: view.project, source: view.entry, source_head: view.revision,
                   test: null, test_head: null, language: byId("code-review-language").value, action: "review" };
  await showCodePreview(view, intent, null);
});

click("code-dismiss", async () => {
  codePreview = null;
  byId("code-confirm").hidden = true;
});

click("code-start", async () => {
  const view = codeView;
  const start = codePreview;
  if (!view || !start || view.starting) return;
  view.starting = true;
  view.receipt = start;
  byId("code-start").disabled = true;
  sessionStorage.setItem(codeStorage(view), JSON.stringify(start));
  try {
    const { job } = await api(start.intent.action === "review" ? "code-start" : "test-start", start);
    const receipt = { project: view.project, job, incarnation: start.incarnation };
    sessionStorage.setItem(codeStorage(view), JSON.stringify(receipt));
    if (codeView === view) {
      codePreview = null;
      byId("code-confirm").hidden = true;
      watchCodeRun(view, receipt).catch(problem);
    }
  } catch (error) {
    if (["preview_expired", "source_changed", "preview_changed", "ledger_changed"].includes(error.message)) {
      sessionStorage.removeItem(codeStorage(view));
      view.receipt = null;
      if (codeView === view) {
        codePreview = null;
        byId("code-confirm").hidden = true;
      }
    }
    throw error;
  } finally {
    view.starting = false;
    byId("code-start").disabled = false;
  }
});

async function watchCodeRun(view, receipt) {
  view.job = receipt;
  for (let polls = 0; polls < 150 && codeView === view && view.job === receipt; polls += 1) {
    let result;
    try {
      result = await api("code-status", receipt);
    } catch (error) {
      if (codeView !== view || view.job !== receipt) return;
      throw error;
    }
    if (codeView !== view || view.job !== receipt) return;
    const labels = { queued: "Waiting for a Studio",
                     running: result.action === "review" ? "Review running" : "Tests running", passed: "Tests passed",
                     tests_failed: "Tests failed", no_tests: "No tests discovered", timed_out: "Tests timed out",
                     cancelled: "Run cancelled", stale: "Run interrupted", infrastructure_failed: "Test service failed",
                     complete: "Review complete", partial: "Partial review", withheld: "Review withheld",
                     failed: "Review failed" };
    byId("code-status").textContent = (labels[result.state] ?? result.state) +
      (result.cleanup === "pending" && !["queued", "running"].includes(result.state) ? " · Confirming cleanup" : "");
    byId("code-run-revision").textContent = "Source revision " + result.source_head +
      (result.test_head ? " · Test revision " + result.test_head : "");
    byId("code-output").textContent = result.result?.stdout ?? "";
    byId("code-output").hidden = !result.result?.stdout;
    const findings = byId("code-findings");
    findings.replaceChildren();
    for (const finding of result.result?.findings ?? []) {
      const item = document.createElement("li");
      const title = document.createElement("strong");
      title.textContent = `${finding.severity} · ${finding.class} · lines ${finding.first}–${finding.last} · ${finding.origin}`;
      item.append(title);
      for (const value of [finding.risk, finding.correction, finding.regression]) {
        const line = document.createElement("p");
        line.textContent = value;
        item.append(line);
      }
      findings.append(item);
    }
    if (result.state === "complete" && !result.result?.findings?.length) {
      byId("code-status").textContent = "No findings from the configured static rules and local reviewer.";
    }
    const active = ["queued", "running"].includes(result.state);
    byId("code-stop").hidden = !active;
    if (!active && result.cleanup === "confirmed") {
      await loadCodeHistory(view);
      return;
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
}

click("code-stop", async () => {
  if (codeView?.job) await api("code-stop", codeView.job);
});

function approvalStorage(selected) {
  return "fios.handout." + selected.project + "." + selected.entry;
}

async function recoverApproval() {
  const selected = { project: project.id, entry: entry.id };
  const saved = localStorage.getItem(approvalStorage(selected));
  if (saved) return pollApproval(JSON.parse(saved));
  try {
    const result = await api("handout-preview", selected);
    if (entry?.id === selected.entry) showEdition({ ...selected, ...result }, true);
  } catch (error) {
    if (error.message !== "stale_edition") throw error;
  }
}

function showEdition(edition, approved) {
  handout = edition;
  byId("handout-text").textContent = edition.text;
  byId("handout-text").hidden = false;
  byId("approve-handout").hidden = approved;
  byId("player-preview").hidden = !approved || entry?.kind !== "handout";
  byId("withdraw-handout").hidden = !approved;
  byId("handout-status").textContent = approved
    ? "Approved player edition. Downloaded copies remain with their recipients."
    : "Review this exact text before approving it for players.";
}

async function pollApproval(request) {
  const storage = approvalStorage(request);
  const active = () => entry?.id === request.entry && project?.id === request.project;
  try {
    for (let attempt = 0; attempt < 64 && active(); attempt += 1) {
      const { project: id, incarnation, key } = request;
      let result;
      try {
        result = await api("handout-approval-status", { project: id, incarnation, key });
      } catch (error) {
        if (error.message !== "unknown_receipt") throw error;
        result = await api("handout-approve", request);
      }
      if (result.state !== "pending") {
        localStorage.removeItem(storage);
        if (!active()) return;
        if (result.state === "approved") {
          const edition = await api("handout-preview", { project: id, entry: entry.id });
          if (active()) showEdition({ project: id, entry: request.entry, ...edition }, true);
        } else {
          byId("handout-status").textContent = "Approval " + result.state + ". Review the edition to try again.";
        }
        return;
      }
      if (active()) byId("handout-status").textContent = "Checking the player edition…";
      await new Promise((resolve) => setTimeout(resolve, Math.min(1500, 300 * (attempt + 1))));
    }
  } catch (error) {
    if (error.message === "ledger_changed" || error.message === "stale_edition") {
      localStorage.removeItem(storage);
    }
    if (active()) {
      byId("handout-status").textContent = "Approval status is unavailable. Reopen this entry to check again.";
    }
  }
}

click("review-handout", async () => {
  const selected = { project: project.id, entry: entry.id };
  if (localStorage.getItem(approvalStorage(selected))) return recoverApproval();
  const edition = await api("handout-candidate", selected);
  if (entry?.id === selected.entry) showEdition({ ...selected, ...edition }, false);
});
click("approve-handout", async () => {
  const { project: id, entry: selected, preview, incarnation } = handout;
  const request = { project: id, entry: selected, preview, incarnation, key: crypto.randomUUID() };
  const storage = approvalStorage(request);
  const prior = localStorage.getItem(storage);
  if (prior) return pollApproval(JSON.parse(prior));
  localStorage.setItem(storage, JSON.stringify(request));
  byId("approve-handout").hidden = true;
  await pollApproval(request);
});
click("player-preview", async () => {
  const selected = { project: project.id, entry: entry.id };
  const edition = await api("handout-preview", selected);
  if (entry?.id !== selected.entry) return;
  handout = { ...selected, ...edition };
  byId("player-text").textContent = edition.text;
  byId("player-status").textContent = "Downloaded copies remain with their recipients.";
  document.querySelector("main").hidden = true;
  byId("player-view").hidden = false;
  byId("download-handout").focus();
});
click("close-player", async () => {
  byId("player-text").textContent = "";
  byId("player-view").hidden = true;
  document.querySelector("main").hidden = false;
  byId("player-preview").focus();
});
click("download-handout", async () => {
  const { project: id, entry: selected, preview } = handout;
  const response = await fetch("/api/v1/chat/project-handout-download", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Chat-CSRF": csrf },
    body: JSON.stringify({ project: id, entry: selected, preview }),
  });
  if (!response.ok) {
    byId("player-text").textContent = "";
    byId("player-status").textContent = "This edition is unavailable. Return to the Project to review it.";
    return;
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "handout.txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
click("withdraw-handout", async () => {
  const { project: id, entry: selected, preview } = handout;
  await api("handout-withdraw", { project: id, entry: selected, preview });
  if (entry?.id === selected) {
    editEntry(entry);
    byId("handout-status").textContent = "Player edition withdrawn.";
  }
});


function updateModes() {
  const mode = byId("mode").value;
  const model = byId("project-model");
  const previous = model.value;
  model.replaceChildren();
  for (const [alias, modes] of Object.entries(writingOptions?.aliases ?? {})) {
    if (!modes.includes(mode)) continue;
    const option = document.createElement("option");
    option.value = option.textContent = alias;
    model.append(option);
  }
  if (Array.from(model.options).some(({ value }) => value === previous)) model.value = previous;
  byId("brief").hidden = mode === "handout";
  byId("brief").required = mode !== "handout";
  byId("handout-brief-help").hidden = mode !== "handout";
  byId("generate-button").disabled = !model.value || (mode === "handout" && !entry) || Boolean(writing);
}

function generationKey(id) {
  return "fios.generation." + id;
}

async function openNarration(id) {
  const options = await api("generation-options", { project: id });
  if (project?.id !== id) return;
  writingOptions = options;
  updateModes();
  byId("generation-status").textContent = byId("project-model").value ? "" : "No qualified model for this mode.";
  const saved = sessionStorage.getItem(generationKey(id));
  if (saved) {
    writing = JSON.parse(saved);
    await monitorDraft(writing);
  }
}

async function monitorDraft(run) {
  const active = () => writing === run && project?.id === run.project;
  while (active()) {
    const result = await api("generation-status", run);
    if (!active()) return;
    const pending = ["queued", "preparing", "running", "stopping"].includes(result.state);
    byId("stop-generation").hidden = !pending || result.state === "stopping";
    byId("generation-status").textContent = result.reason === "waiting_capacity" ? "Waiting for qualified model capacity…"
      : result.reason === "restore_quarantine" ? "Waiting for worker recovery after restore…"
      : pending ? "Draft " + result.state + "…"
      : result.answer ? result.sources.length + " sources used. " + result.omitted + " optional sources omitted."
      : result.reason === "context_limit" ? "Required material is too long for this model."
      : "Draft " + result.state + ".";
    if (pending) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      continue;
    }
    if (result.answer && !result.review) {
      const sources = byId("generation-sources");
      sources.replaceChildren();
      for (const source of result.sources) {
        appendChoice(sources, source.title, async () => {
          const item = await api("read", { project: run.project, entry: source.entry });
          if (active()) editEntry(item);
        });
      }
      byId("draft-title").value = "Draft";
      byId("draft-text").value = result.answer;
      byId("review-draft").hidden = false;
    } else {
      sessionStorage.removeItem(generationKey(run.project));
      writing = null;
    }
    updateModes();
    return;
  }
}

submit("generate", async () => {
  const mode = byId("mode").value;
  const request = {
    project: project.id, mode, alias: byId("project-model").value,
    brief: mode === "handout" ? entry.id : byId("brief").value,
    required: mode === "handout" || !entry ? [] : [{ entry: entry.id, revision: entry.revision }],
    incarnation: writingOptions.incarnation,
  };
  const fingerprint = JSON.stringify(request);
  if (writingRequest?.fingerprint !== fingerprint) {
    writingRequest = { fingerprint, key: crypto.randomUUID() };
  }
  const result = await api("generate", { ...request, key: writingRequest.key });
  writingRequest = null;
  const run = { project: request.project, job: result.job };
  sessionStorage.setItem(generationKey(run.project), JSON.stringify(run));
  if (project?.id !== run.project) return;
  writing = run;
  updateModes();
  monitorDraft(run).catch(problem);
});
click("stop-generation", async () => { if (writing) await api("generation-stop", writing); });
async function reviewDraft(outcome) {
  const run = writing;
  await write("generation-review", { ...run, outcome,
    title: outcome === "accept" ? byId("draft-title").value : null,
    body: outcome === "accept" ? byId("draft-text").value : null });
  sessionStorage.removeItem(generationKey(run.project));
  if (writing !== run) return;
  writing = null;
  byId("review-draft").hidden = true;
  updateModes();
  await loadEntries();
}
submit("review-draft", () => reviewDraft("accept"));
click("dismiss-draft", () => reviewDraft("dismiss"));
byId("mode").addEventListener("change", updateModes);
