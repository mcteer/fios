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
    invalid_art_brief: "Check the art brief and shorten it if needed.",
    art_trial_prompt: "This trial accepts the lavender garden prompt only.",
    code_unavailable: "A qualified code service is unavailable.",
    source_changed: "A source revision changed. Reopen the source and preview again.",
  };
  status.textContent = messages[error.message] ?? "The request could not be completed. You can retry.";
}

function click(id, handler) {
  byId(id).addEventListener("click", () => handler().catch(problem));
}

function submit(id, handler, available = () => true) {
  byId(id).addEventListener("submit", async (event) => {
    event.preventDefault();
    const submitter = event.submitter;
    if (submitter) submitter.disabled = true;
    try { await handler(); } catch (error) { problem(error); }
    finally { if (submitter) submitter.disabled = !available(); }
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

const photoLink = /^#([a-f0-9]{32})\/photos$/.exec(location.hash);
const sourceLink = /^#([a-f0-9]{32})\/source\/([a-f0-9]{32})$/.exec(location.hash);
const draftLink = /^#([a-f0-9]{32})\/draft\/([a-f0-9]{32})$/.exec(location.hash);
const directImagePage = location.pathname === "/image";
if (directImagePage && !location.hash) location.replace("/chat#create-image");

async function loadProjects(before = null, target = null) {
  let page;
  try {
    page = await api("list", { before });
  } catch (error) {
    // The installed legacy controller rejects the valid initial list request.
    if (before !== null || !["invalid", "route"].includes(error.message)) throw error;
    byId("library-empty").hidden = true;
    status.textContent = "Projects are temporarily unavailable.";
    return;
  }
  const list = byId("projects");
  if (!before) list.replaceChildren();
  for (const item of page.items) appendChoice(list, item.title, () => openProject(item));
  byId("library-empty").hidden = list.childElementCount > 0;
  projectsCursor = page.next;
  byId("more-projects").hidden = !page.next;
  if (target) {
    const item = page.items.find(({ id }) => id === target);
    if (item) await openProject(item);
    else if (page.next) await loadProjects(page.next, target);
    else if (directImagePage) status.textContent = "This Project is unavailable. Choose another Project.";
  }
}

async function openProject(item) {
  resetArt();
  project = item;
  history.replaceState(null, "", "#" + item.id);
  const supportsCampaignTools = ["general", "campaign"].includes(item.kind);
  if (directImagePage && !supportsCampaignTools) {
    status.textContent = "Choose a Project with image tools.";
    return;
  }
  byId("title").hidden = false;
  byId("title").textContent = item.title;
  byId("image-project-link").href = "/projects#" + item.id;
  byId("project-title").value = item.title;
  byId("table-preferences").value = item.settings.preferences;
  byId("workspace").hidden = false;
  byId("query").value = query = "";
  status.textContent = "";
  editEntry(null);
  byId("open-art-studio").hidden = !supportsCampaignTools;
  byId("workspace").classList.remove("image-studio-open");
  byId("open-art-tools").hidden = !supportsCampaignTools;
  byId("campaign-art").classList.remove("art-tools-mode");
  byId("open-art-studio").textContent = "Create Image";
  byId("campaign-art").hidden = !supportsCampaignTools;
  byId("campaign-art").open = false;
  byId("art-form").reset();
  artSubjects = [];
  byId("art-subjects").replaceChildren();
  byId("art-reference-form").reset();
  delete byId("art-reference-form").dataset.reference;
  delete byId("art-reference-form").dataset.digest;
  byId("art-reference-form").hidden = true;
  byId("art-reference-status").textContent = "";
  byId("art-effective").hidden = true;
  byId("art-effective").open = false;
  byId("art-preview").hidden = true;
  byId("art-preview").textContent = "";
  byId("art-status").textContent = "";
  if (directImagePage) {
    setArtMode(photoLink?.[1] === item.id);
    return;
  }
  await loadEntries();
  byId("narration").hidden = !supportsCampaignTools;
  byId("review-draft").hidden = true;
  byId("stop-generation").hidden = true;
  byId("generation-sources").replaceChildren();
  writing = null;
  writingOptions = null;
  if (supportsCampaignTools) await openNarration(item.id);
  if (sourceLink?.[1] === item.id) {
    const selected = await api("read", {project: item.id, entry: sourceLink[2]});
    if (project?.id === item.id) editEntry(selected);
  }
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
  illustration = null;
  clearIllustration();
  byId("art-illustration").hidden = true;
  showArtPublication(artPublication);
  if (byId("art-use-player-source").checked) {
    byId("art-use-player-source").checked = false;
    byId("art-form").dispatchEvent(new Event("input"));
  }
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
  byId("revision-history").hidden = !item;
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

submit("settings", async () => {
  const item = project;
  const title = byId("project-title").value;
  const result = await write("rename", { project: item.id, title, version: item.version });
  Object.assign(item, { title, version: result.version });
  if (project === item) byId("title").textContent = title;
  await loadProjects();
  window.fiosSidebar.refreshProjects();
});
submit("preferences", async () => {
  const item = project;
  const preferences = byId("table-preferences").value;
  const result = await write("settings", { project: item.id, preferences, version: item.version });
  item.version = result.version;
  item.settings.preferences = preferences;
  status.textContent = "Preferences saved.";
  await loadProjects();
  window.fiosSidebar.refreshProjects();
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
  if (!confirm("Delete this Project and its notes? Source chats remain in chat history.")) return;
  await write("delete", { project: item.id, version: item.version });
  if (project === item) {
    resetArt();
    project = null;
    entry = null;
    await openCodeTools(null);
    location.hash = "";
    byId("title").hidden = true;
    byId("workspace").hidden = true;
  }
  status.textContent = "Project deleted.";
  await loadProjects();
  window.fiosSidebar.refreshProjects();
});
click("revision-history", () => loadRevisions());
click("more-revisions", () => loadRevisions(revisionsCursor));
click("more-projects", () => loadProjects(projectsCursor));
click("more-entries", () => loadEntries(entriesCursor));
click("new-entry", async () => { editEntry(null); byId("entry-title").focus(); });
byId("entry-kind").addEventListener("change", sessionField);
window.addEventListener("hashchange", () => {
  const id = /^#([a-f0-9]{32})$/.exec(location.hash)?.[1];
  if (id && id !== project?.id) loadProjects(null, id).catch(problem);
});
loadProjects(null, photoLink?.[1] ?? draftLink?.[1] ?? sourceLink?.[1] ?? /^#([0-9a-f]{32})$/.exec(location.hash)?.[1]).catch(problem);


function codeStorage(view) {
  return `fios.project-test.${view.project}.${view.entry}`;
}

async function openCodeTools(item) {
  const view = ["coding", "general"].includes(project?.kind) && item?.kind === "source"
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
  byId("campaign-art").open = false;
  resetArt();
  document.querySelector("main").hidden = true;
  byId("player-view").hidden = false;
  byId("download-handout").focus();
  clearPlayerIllustration();
  const opened = handout;
  try {
    const approved = await api("art-illustration-open", selected);
    if (!approved.request || handout !== opened || byId("player-view").hidden) return;
    const scope = {project: selected.project, request: approved.request};
    const file = await illustrationMedia("download", scope);
    if (handout !== opened || byId("player-view").hidden) return;
    playerIllustrationRequest = scope;
    playerIllustrationURL = URL.createObjectURL(file);
    byId("player-illustration").src = playerIllustrationURL;
    byId("player-illustration").alt = approved.description;
    byId("player-illustration").hidden = false;
    byId("download-player-illustration").hidden = false;
  } catch (error) {
    if (error.message !== "art_unavailable") throw error;
  }
});
click("close-player", async () => {
  clearPlayerIllustration();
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
  const saved = draftLink?.[1] === id ? JSON.stringify({project: id, job: draftLink[2]})
    : sessionStorage.getItem(generationKey(id));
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

let artOptions = null;
let artPrepared = null;
let artSubjects = [];
let artRequest = null;
let artTimer;
let artURL;
let artBefore;
let artSaved;
let artPublication;
let illustration;
let illustrationURL;
let playerIllustrationURL;

let playerIllustrationRequest;

function clearPlayerIllustration() {
  if (playerIllustrationURL) URL.revokeObjectURL(playerIllustrationURL);
  playerIllustrationURL = playerIllustrationRequest = null;
  byId("player-illustration").removeAttribute("src");
  byId("player-illustration").hidden = true;
  byId("download-player-illustration").hidden = true;
}


function clearArtImage() {
  byId("art-empty").hidden = false;
  byId("art-empty").textContent = "Your image will appear here.";
  byId("art-result").hidden = true;
  byId("art-result").removeAttribute("src");
  if (artURL) URL.revokeObjectURL(artURL);
  artURL = null;
}

function resetArt() {
  illustration = null;
  clearIllustration();
  byId("art-illustration").hidden = true;
  showArtPublication(null);
  resetSwap();
  clearTimeout(artTimer);
  clearArtImage();
  artPrepared = artRequest = artOptions = artBefore = artSaved = null;
  for (const id of ["art-generate", "art-cancel", "art-regenerate", "art-recent", "art-older"]) byId(id).hidden = true;
  byId("art-history").replaceChildren();
}

async function showArt(id) {
  clearTimeout(artTimer);
  clearArtImage();
  artSaved = null;
  showArtPublication(null);
  byId("art-regenerate").hidden = true;
  const view = artRequest = { project: project.id, request: id };
  async function refresh() {
    if (artRequest !== view) return;
    const result = await api("art-status", view);
    if (artRequest !== view) return;
    const active = ["queued", "running", "checking"].includes(result.state);
    byId("art-cancel").hidden = !active;
    byId("art-status").textContent = result.state === "withheld"
      ? "Generation of illicit content is not permitted on this platform."
      : "Artwork " + result.state + ".";
    const stages = {queued: "Waiting for a Studio…", running: "Creating your image…", checking: "Reviewing the image…"};
    if (stages[result.state]) byId("art-empty").textContent = stages[result.state];
    else if (result.state !== "ready") byId("art-empty").textContent = "No image available for this request.";
    if (active) {
      artTimer = setTimeout(() => refresh().catch(problem), 1200);
    } else if (result.state === "ready") {
      const res = await fetch("/api/v1/chat/project-art-image", { method: "POST",
        headers: {"Content-Type": "application/json", "X-Chat-CSRF": csrf}, body: JSON.stringify(view) });
      if (!res.ok || res.headers.get("Content-Type") !== "image/png") throw new Error("art_unavailable");
      const image = await res.blob();
      if (artRequest !== view) return;
      artURL = URL.createObjectURL(image);
      byId("art-result").src = artURL;
      byId("art-result").alt = result.description || "Reviewed private campaign artwork";
      byId("art-result").hidden = false;
      byId("art-empty").hidden = true;
      if (result.preview) showArtPublication({...view, ...result});
      byId("art-status").textContent = "Artwork ready · " + result.size.join(" × ") + " · Seed " + result.seed;
      if (result.preview) byId("art-status").textContent += result.approved ? " · Approved for players" : " · Awaiting GM approval";
      if (result.settings && !result.needs_reference && artOptions?.generation) {
        artSaved = result.settings;
        byId("art-regenerate").hidden = false;
      }
    }
  }
  await refresh();
}

function showArtPublication(value) {
  artPublication = value;
  byId("art-approve").hidden = !value || value.approved;
  byId("art-withdraw").hidden = !value?.approved;
  byId("art-illustrate").hidden = !value?.approved || entry?.kind !== "handout";
}

for (const command of ["approve", "withdraw"]) {
  click("art-" + command, async () => {
    const {project, request, preview} = artPublication;
    await api("art-" + command, {project, request, preview});
    if (artRequest?.request === request) await showArt(request);
  });
}

function clearIllustration() {
  if (illustrationURL) URL.revokeObjectURL(illustrationURL);
  illustrationURL = null;
  byId("art-illustration-zoom").hidden = true;
  byId("art-illustration-zoom").removeAttribute("href");
  byId("art-illustration-image").removeAttribute("src");
  byId("art-illustration-text").textContent = "";
  for (const action of ["approve", "download", "withdraw", "cancel"]) byId("art-illustration-" + action).hidden = true;
}

async function illustrationMedia(action, scope) {
  const response = await fetch("/api/v1/chat/project-art-illustration-" + action, {
    method: "POST", headers: {"Content-Type": "application/json", "X-Chat-CSRF": csrf},
    body: JSON.stringify(scope)
  });
  if (!response.ok || response.headers.get("Content-Type") !== "image/png") throw Error("art_unavailable");
  return response.blob();
}

async function showIllustration(selection) {
  const {scope, storage} = selection;
  clearIllustration();
  byId("art-illustration").hidden = false;
  for (let attempt = 0; attempt < 305 && illustration === selection; attempt += 1) {
    const result = await api("art-illustration-status", scope);
    if (illustration !== selection) return;
    byId("art-illustration-status").textContent = result.state;
    byId("art-illustration-cancel").hidden = !["queued", "running", "checking"].includes(result.state);
    if (result.state === "ready") {
      const image = await illustrationMedia("preview", scope);
      if (illustration !== selection) return;
      illustrationURL = URL.createObjectURL(image);
      byId("art-illustration-image").src = illustrationURL;
      byId("art-illustration-zoom").href = illustrationURL;
      byId("art-illustration-zoom").hidden = false;
      byId("art-illustration-text").textContent = result.text;
      selection.preview = result.preview;
      byId("art-illustration-approve").hidden = result.approved;
      byId("art-illustration-download").hidden = !result.approved;
      byId("art-illustration-withdraw").hidden = !result.approved;
      return;
    }
    if (!["queued", "running", "checking"].includes(result.state)) {
      localStorage.removeItem(storage);
      return;
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
}

click("art-illustrate", async () => {
  const scope = {project: project.id, entry: entry.id, art: artPublication.request, incarnation: artOptions.generation};
  const storage = "fios.illustration." + scope.project + "." + scope.entry + "." + scope.art;
  const prior = JSON.parse(localStorage.getItem(storage) || "null");
  const saved = prior?.incarnation === scope.incarnation ? prior : {...scope, key: crypto.randomUUID()};
  localStorage.setItem(storage, JSON.stringify(saved));
  const result = await api("art-illustrate", saved);
  if (project?.id !== scope.project || entry?.id !== scope.entry) return;
  await showIllustration(illustration = {scope: {project: scope.project, request: result.request},
    storage});
});

for (const action of ["approve", "withdraw"]) {
  click("art-illustration-" + action, async () => {
    const current = illustration;
    await api("art-illustration-" + action, {...current.scope, preview: current.preview});
    if (illustration !== current) return;
    if (action === "withdraw") {
      localStorage.removeItem(current.storage);
      clearIllustration();
      byId("art-illustration-status").textContent = "Illustrated handout withdrawn.";
    } else {
      await showIllustration(current);
    }
  });
}

click("art-illustration-cancel", async () => {
  const current = illustration;
  if (current) await api("art-stop", current.scope);
});

click("art-illustration-download", async () => {
  const current = illustration;
  const file = await illustrationMedia("download", current.scope);
  if (illustration !== current) return;
  saveIllustration(file);
});

click("download-player-illustration", async () => {
  const opened = handout;
  if (!playerIllustrationRequest) return;
  const file = await illustrationMedia("download", playerIllustrationRequest);
  if (handout === opened && !byId("player-view").hidden) saveIllustration(file);
});

function saveIllustration(file) {
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = "handout.png";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function artHistory(older = false) {
  const selected = project.id;
  const data = {project: selected};
  if (older) data.before = artBefore;
  const page = await api("art-history", data);
  if (project?.id !== selected) return;
  const list = byId("art-history");
  if (!older) list.replaceChildren();
  for (const item of page.items) {
    appendChoice(list, item.state + " · " + item.request.slice(0, 8), () => showArt(item.request));
  }
  byId("art-recent").hidden = !list.children.length;
  artBefore = page.before;
  byId("art-older").hidden = !artBefore;
}
click("art-older", () => artHistory(true));
click("art-regenerate", async () => {
  if (!artSaved || !artOptions?.generation) return;
  artPrepared = {...artSaved, project: project.id, incarnation: artOptions.generation,
    key: crypto.randomUUID(), seed: crypto.getRandomValues(new Uint32Array(1))[0]};
  byId("art-regenerate").hidden = true;
  byId("art-generate").hidden = false;
  byId("art-generate").focus();
  byId("art-status").textContent = "Original settings restored. Generate to use a new seed.";
});
document.addEventListener("visibilitychange", () => {
  if (!artRequest) return;
  const id = artRequest.request;
  if (document.hidden) {
    clearArtImage();
    clearTimeout(artTimer);
    // Fence any pending fetch before the page is shown again.
    artRequest = {project: project.id, request: id};
  } else if (byId("campaign-art").open) showArt(id).catch(problem);
});
click("art-cancel", async () => {
  const view = artRequest;
  if (view) await api("art-stop", view);
  if (view && view === artRequest) {
    await showArt(view.request);
    if (project?.id === view.project) await artHistory();
  }
});
async function submitArtwork() {
  const ready = artPrepared;
  if (!ready) return;
  byId("art-generate").disabled = true;
  byId("art-status").textContent = "Submitting image request…";
  try {
    const receipt = await api("art-submit", ready);
    if (artPrepared !== ready) return;
    artPrepared = null;
    byId("art-generate").hidden = true;
    if (ready.reference) {
      const ref = byId("art-reference-form").dataset;
      delete ref.reference;
      delete ref.digest;
      byId("art-reference-status").textContent = "Reference assigned to this request.";
    }
    await artHistory();
    if (project?.id === ready.project) await showArt(receipt.request);
  } finally {
    byId("art-generate").disabled = false;
  }
}
click("art-generate", submitArtwork);

function updateArtLineage() {
  const selector = byId("art-lineage");
  const species = byId("art-species").value;
  const lineages = artOptions?.lineages[species] ?? [];
  selector.replaceChildren(new Option("Default", ""), ...lineages.map((name) => new Option(name, name)));
  const figure = byId("art-figure");
  const build = byId("art-build");
  byId("art-add-subject").disabled = !species || artSubjects.length >= 6;
  figure.disabled = !species;
  build.disabled = !species;
  if (!species) {
    figure.value = "";
    build.value = "";
  }
}

function artUnavailableMessage() {
  return artOptions?.generation_state === "awaiting_qualification"
    ? "Generation is unavailable until a Studio is qualified."
    : "Image generation is unavailable because this server has no Studio renderer configured.";
}

async function loadArtOptions() {
  const selected = project?.id;
  const edition = byId("art-edition").value;
  const options = await api("art-options", { project: selected, edition });
  if (project?.id !== selected || byId("art-edition").value !== edition) return;
  artOptions = options;
  byId("swap-submit").disabled = !options.head_swap;
  byId("swap-status").textContent = options.head_swap ? "" : "Head replacement awaits Studio qualification.";
  byId("art-species").disabled = artSubjects.length >= 6;
  artPrepared = null;
  byId("art-generate").hidden = true;
  byId("art-reference-panel").hidden = !options.reference_upload;
  byId("art-reference-form").hidden = !options.reference_upload;
  updateArtPrimary();
  byId("art-species").replaceChildren(new Option("No preset", ""),
    ...options.species.map((name) => new Option(name, name)),
    ...options.supplements.map((name) => new Option(name + " (supplement)", name)));
  updateArtSizes();
  updateArtDimensions();
  updateArtLineage();
  if (options.generation) {
    byId("art-status").textContent = "Ready to generate.";
    await artHistory();
  } else {
    byId("art-status").textContent = artUnavailableMessage();
  }
}

function artToolsOpen() {
  return byId("campaign-art").classList.contains("art-tools-mode");
}

function updateArtPrimary() {
  const player = artToolsOpen() && byId("art-player-description").value.trim();
  byId("art-primary").textContent = artToolsOpen()
    ? (player && artOptions?.generation ? "Review player prompt" : artOptions?.generation ? "Generate" : "Preview prompt")
    : "Generate";
}

function setArtMode(tools) {
  const panel = byId("campaign-art");
  panel.classList.toggle("art-tools-mode", tools);
  // Switching modes drops any prepared action so a private prompt cannot
  // inherit a character, portrait or sharing decision from the tools.
  byId("art-form").dispatchEvent(new Event("input"));
  byId("art-heading").textContent = tools ? "Artwork tools" : "Create Image";
  panel.open = true;
}

click("open-art-studio", async () => {
  if (byId("campaign-art").open) byId("campaign-art").open = false;
  else setArtMode(false);
});
click("open-art-tools", async () => setArtMode(true));
byId("campaign-art").addEventListener("toggle", () => {
  const open = byId("campaign-art").open;
  byId("workspace").classList.toggle("image-studio-open", open);
  byId("open-art-studio").textContent = open ? "Back to Project" : "Create Image";
  byId("open-art-tools").hidden = open || !["campaign", "general"].includes(project?.kind);
  if (open) {
    loadArtOptions().catch(problem);
    byId("art-brief").focus();
  } else resetArt();
});
byId("art-edition").addEventListener("change", () => {
  artSubjects = [];
  byId("art-subjects").replaceChildren();
  loadArtOptions().catch(problem);
});
byId("art-species").addEventListener("change", updateArtLineage);
function updateArtSizes() {
  const select = byId("art-aspect");
  const current = select.value || "1:1";
  const names = {"1:1": "Square", "4:3": "Landscape", "3:4": "Portrait",
    "16:9": "Wide", "9:16": "Tall"};
  const sizes = artOptions?.resolutions[byId("art-size").value] ?? {};
  select.replaceChildren(...Object.entries(sizes).map(([ratio, [width, height]]) =>
    new Option((names[ratio] || ratio) + " (" + ratio + ") · " + width + " × " + height, ratio)));
  if (Object.hasOwn(sizes, current)) select.value = current;
}
byId("art-size").addEventListener("change", updateArtSizes);

function updateArtDimensions() {
  const select = byId("art-ratio");
  const ratio = select.value;
  const sizes = artOptions?.resolutions[byId("art-resolution").value] ?? {};
  select.replaceChildren(...Object.entries(sizes).map(([value, [width, height]]) =>
    new Option(value + " · " + width + " × " + height, value)));
  if (Object.hasOwn(sizes, ratio)) select.value = ratio;
}
byId("art-resolution").addEventListener("change", updateArtDimensions);
function artSubject() {
  const species = byId("art-species").value;
  if (!species) return null;
  return {species, name: byId("art-name").value.trim() || (artSubjects.length ? "Subject " + (artSubjects.length + 1) : "Subject"),
    lineage: byId("art-lineage").value, palette: byId("art-palette").value,
    appearance: byId("art-appearance").value, figure: byId("art-figure").value, build: byId("art-build").value};
}

function showArtSubjects() {
  const list = byId("art-subjects");
  list.replaceChildren();
  for (const person of artSubjects) {
    appendChoice(list, "Remove " + person.name + " (" + person.species + ")", async () => {
      artSubjects = artSubjects.filter((other) => other !== person);
      showArtSubjects();
      byId("art-species").focus();
    });
  }
  byId("art-species").disabled = artSubjects.length >= 6;
  updateArtLineage();
  byId("art-form").dispatchEvent(new Event("input"));
}

click("art-add-subject", async () => {
  const person = artSubject();
  if (!person || artSubjects.length >= 6) return;
  artSubjects = [...artSubjects, person];
  for (const field of ["species", "lineage", "name", "palette", "appearance", "figure", "build"]) {
    byId("art-" + field).value = "";
  }
  showArtSubjects();
  (artSubjects.length < 6 ? byId("art-species") : byId("art-brief")).focus();
});
byId("art-form").addEventListener("input", () => {
  updateArtPrimary();
  artPrepared = null;
  byId("art-effective").hidden = true;
  byId("art-effective").open = false;
  byId("art-generate").hidden = true;
  byId("art-preview").hidden = true;
  byId("art-preview").textContent = "";
});
submit("art-form", async () => {
  if (artOptions?.generation && artPrepared && !artPrepared.player) return submitArtwork();
  const selected = project.id;
  const form = byId("art-form");
  const tools = artToolsOpen();
  const prompt = byId("art-brief").value;
  const description = tools ? byId("art-player-description").value.trim() : "";
  const useSource = tools && byId("art-use-player-source").checked;
  const entryId = entry?.id;
  const currentReference = tools && byId("art-reference-form").dataset.reference;
  if ((description && currentReference) || (useSource && (!description || !entryId))) throw Error("invalid_art_brief");
  const snapshot = [...form.elements].map((field) => field.value).join("\u0000") + description;
  const draft = tools ? artSubject() : null;
  const subjects = tools ? [...artSubjects] : [];
  if (draft) subjects.push(draft);
  const savedSubjects = artSubjects;
  if (!tools && !artOptions?.generation) {
    await loadArtOptions();
    if (project?.id !== selected || artToolsOpen() || byId("art-brief").value !== prompt) return;
    if (!artOptions?.generation) {
      byId("art-status").textContent = artUnavailableMessage() + " Your prompt is still here.";
      return;
    }
  }
  const resolution = byId("art-size").value;
  const ratio = byId("art-aspect").value;
  if (!tools && !ratio) return;
  const fields = {project: selected, brief: prompt, subjects,
    edition: tools ? byId("art-edition").value : "campaign",
    style: tools ? byId("art-style").value : "fantasy",
    setting: tools ? byId("art-setting").value : "medieval",
    ratio: tools ? byId("art-ratio").value : ratio,
    resolution: tools ? byId("art-resolution").value : resolution};
  if (!tools && artOptions.generation) {
    artPrepared = {...fields, key: crypto.randomUUID(), seed: crypto.getRandomValues(new Uint32Array(1))[0],
      incarnation: artOptions.generation};
    return submitArtwork();
  }
  if (description) fields.player = {description, sources: []};
  if (useSource) {
    const source = await api("art-player-source", {project: selected, entry: entryId});
    fields.player.sources.push(source.source);
  }
  const result = await api("art-prepare", fields);
  if (project?.id !== selected || artToolsOpen() !== tools ||
      (tools && (useSource !== byId("art-use-player-source").checked || artSubjects !== savedSubjects)) ||
      (useSource && entry?.id !== entryId) || snapshot !== [...form.elements].map((field) => field.value).join("\u0000") +
        (tools ? byId("art-player-description").value.trim() : "")) return;
  byId("art-preview").textContent = description ? result.brief + "\n\nPlayer description\n" + description : result.brief;
  byId("art-preview").hidden = false;
  byId("art-effective").hidden = false;
  byId("art-effective").open = Boolean(description || !artOptions?.generation);
  if (!artOptions?.generation) byId("art-status").textContent = "Prompt ready. A qualified Studio is needed to generate an image.";
  if (artOptions?.generation) {
    const ref = byId("art-reference-form").dataset;
    artPrepared = {...fields, key: crypto.randomUUID(), seed: crypto.getRandomValues(new Uint32Array(1))[0],
      incarnation: artOptions.generation};
    if (tools && !description && ref.reference) artPrepared.reference = {reference: ref.reference, digest: ref.digest};
    if (!description) return submitArtwork();
    byId("art-generate").textContent = "Generate player candidate";
    byId("art-generate").hidden = false;
    byId("art-generate").focus();
  }
});

// Local previews display only the files the GM picked. A derived image comes
// back through the same checked, owner-scoped media route as other campaign art.
const swapParts = {};
let pendingSwap = null;
for (const [role, label] of [["portrait", "Person’s portrait"], ["character", "Character artwork"]]) {
  const fieldset = document.createElement("fieldset");
  const legend = document.createElement("legend");
  legend.textContent = label;
  const file = document.createElement("input");
  file.type = "file";
  file.accept = "image/png,image/jpeg,image/heic,.heic";
  file.required = true;
  file.setAttribute("aria-label", label);
  const frame = document.createElement("div");
  frame.className = "swap-frame";
  const preview = document.createElement("img");
  preview.alt = label + " for region selection";
  const outline = document.createElement("span");
  frame.append(preview, outline);
  frame.hidden = true;
  const help = document.createElement("p");
  help.textContent = "Click two opposite corners or enter the region edges as percentages.";
  const fields = [];
  const defaults = [25, 10, 75, 65];
  const part = swapParts[role] = {file, fields, frame, preview, url: null, receipt: null, start: null};

  function draw() {
    const [left, top, right, bottom] = fields.map(field => Number(field.value));
    Object.assign(outline.style, {left: left + "%", top: top + "%",
      width: Math.max(0, right - left) + "%", height: Math.max(0, bottom - top) + "%"});
  }
  fieldset.append(legend, file, frame, help);
  ["Left", "Top", "Right", "Bottom"].forEach((name, i) => {
    const wrap = document.createElement("label");
    wrap.textContent = name + " (%)";
    const input = document.createElement("input");
    input.type = "number"; input.min = 0; input.max = 100; input.step = 0.1;
    input.defaultValue = String(defaults[i]); input.required = true;
    wrap.append(input); fieldset.append(wrap); fields.push(input);
    input.addEventListener("input", draw);
  });
  file.addEventListener("change", () => {
    if (part.url) URL.revokeObjectURL(part.url);
    part.receipt = null;
    part.start = null;
    part.url = file.files[0] ? URL.createObjectURL(file.files[0]) : null;
    frame.hidden = !part.url;
    if (part.url) preview.src = part.url; else preview.removeAttribute("src");
    draw();
  });
  frame.addEventListener("click", event => {
    if (file.disabled) return;
    const bounds = preview.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const position = [event.clientX - bounds.left, event.clientY - bounds.top].map((n, i) =>
      Math.max(0, Math.min(100, Math.round(n / (i ? bounds.height : bounds.width) * 1000) / 10)));
    if (!part.start) {
      part.start = position;
      byId("swap-status").textContent = "Select the opposite corner of the " + label.toLowerCase() + " region.";
      return;
    }
    [Math.min(part.start[0], position[0]), Math.min(part.start[1], position[1]),
      Math.max(part.start[0], position[0]), Math.max(part.start[1], position[1])].forEach((n,i) => fields[i].value = n);
    part.start = null;
    pendingSwap = null;
    draw();
    byId("swap-status").textContent = label + " region selected.";
  });
  byId("swap-images").append(fieldset);
}

function resetSwap() {
  pendingSwap = null;
  byId("swap-form").reset();
  byId("swap-panel").open = false;
  byId("swap-submit").disabled = true;
  byId("swap-status").textContent = "";
  for (const part of Object.values(swapParts)) {
    if (part.url) URL.revokeObjectURL(part.url);
    part.url = part.receipt = part.start = null;
    part.frame.hidden = true;
    part.preview.removeAttribute("src");
  }
}
byId("swap-form").addEventListener("input", () => pendingSwap = null);
submit("swap-form", async () => {
  if (!artOptions?.head_swap || !byId("swap-consent").checked) return;
  const selected = project.id;
  const note = byId("swap-status");
  const form = byId("swap-form");
  const check = () => project?.id === selected && byId("swap-consent").checked;
  const locked = [...form.elements].filter(field => !field.disabled);
  // Keep the two selections and permission stable while their receipts are created.
  for (const field of locked) field.disabled = true;
  try {
    if (!pendingSwap) {
      const inputs = {};
      for (const [role, part] of Object.entries(swapParts)) {
        const photo = part.file.files[0];
        const box = part.fields.map(field => Math.round(Number(field.value) * 10));
        if (!photo || photo.size > 12 * 1024 ** 2 || box[0] >= box[2] || box[1] >= box[3]) {
          note.textContent = "Choose two images under 12 MiB and a valid region in each.";
          return;
        }
        inputs[role] = {photo, box};
      }
      for (const [role, part] of Object.entries(swapParts)) {
        const {photo} = inputs[role];
        if (part.receipt && part.receipt.until > Date.now()) continue;
        note.textContent = "Preparing the " + role + " image…";
        const response = await fetch("/api/v1/chat/project-art-reference", {method: "POST",
          headers: {"Content-Type": "application/octet-stream", "X-Art-Project": selected,
            "X-Art-Photo-Permission": "confirmed", "X-Chat-CSRF": csrf}, body: photo});
        if (!check() || part.file.files[0] !== photo) return;
        if (!response.ok) throw Error("invalid_media");
        part.receipt = {...await response.json(), until: Date.now() + 270000};
      }
      if (!check()) return;
      const handle = part => ({reference: part.receipt.reference, digest: part.receipt.digest});
      pendingSwap = {project: selected, edition: "campaign", style: byId("swap-style").value,
        ratio: "1:1", resolution: "medium", seed: 0, subjects: [], key: crypto.randomUUID(),
        incarnation: artOptions.generation, brief: byId("swap-scene").value.trim(),
        reference: handle(swapParts.portrait), swap: {character: handle(swapParts.character), consent: true,
          size: swapParts.character.receipt.size, mode: byId("swap-mode").value,
          portrait_box: inputs.portrait.box, target_box: inputs.character.box}};
    }
    note.textContent = "Submitting the private edit…";
    const result = await api("art-submit", pendingSwap);
    if (!check()) return;
    resetSwap();
    note.textContent = "Edit submitted.";
    await artHistory();
    if (project?.id === selected) await showArt(result.request);
  } catch (error) {
    if (check() && error.message === "unknown_reference") {
      pendingSwap = null;
      for (const part of Object.values(swapParts)) part.receipt = null;
      note.textContent = "An image expired. Submit again to restage the selected files.";
    } else if (check()) note.textContent = "Edit unavailable. You can retry with the same selections.";
  } finally {
    for (const field of locked) field.disabled = false;
    byId("swap-submit").disabled = !artOptions?.head_swap;
  }
}, () => Boolean(artOptions?.head_swap));

submit("art-reference-form", async () => {
  const selected = project?.id;
  const input = byId("art-photo");
  const photo = input.files[0];
  const note = byId("art-reference-status");
  if (!selected || !photo || !byId("art-photo-permission").checked) return;
  if (photo.size < 1 || photo.size > 12 * 1024 * 1024) {
    note.textContent = "Choose a photo smaller than 12 MiB.";
    return;
  }
  note.textContent = "Preparing photo…";
  try {
    const response = await fetch("/api/v1/chat/project-art-reference", {
      method: "POST",
      headers: {"Content-Type": "application/octet-stream", "X-Art-Project": selected,
        "X-Art-Photo-Permission": "confirmed", "X-Chat-CSRF": csrf},
      body: photo,
    });
    if (project?.id !== selected || input.files[0] !== photo) return;
    note.textContent = response.ok ? "Photo staged for up to five minutes." : "Could not stage this photo.";
    if (response.ok) {
      const reference = await response.json();
      // Keep only the scoped receipt in the browser, never the original bytes.
      if (project?.id === selected && input.files[0] === photo) {
        byId("art-reference-form").dataset.reference = reference.reference;
        byId("art-reference-form").dataset.digest = reference.digest;
        input.value = "";
        artPrepared = null;
        byId("art-generate").hidden = true;
        byId("art-preview").hidden = true;
        byId("art-effective").hidden = true;
        note.textContent = "Portrait attached to your next image request. It expires after five minutes.";
      }
    }
  } catch (error) {
    if (project?.id === selected && input.files[0] === photo) note.textContent = "Photo upload failed.";
  }
});
