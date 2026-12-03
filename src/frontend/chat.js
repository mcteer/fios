"use strict";

const select = (id) => document.getElementById(id);
const csrf = document.querySelector('meta[name="chat-csrf"]').content;
const thread = select("thread");
const transcript = select("chat-transcript");

const statusLine = select("status");
const titles = select("title");
const promptBox = select("prompt");
const inventoryControl = select("inventory");
const clusterUnavailable = "The cluster can’t process this request right now. Please try again later.";
const clusterBusy = "The cluster is busy. Please try again shortly.";
const thinkingLevel = select("thinking-level");
const effortValues = ["low", "medium", "high", "extra-high"];
const effortLabels = ["Low", "Medium", "High", "Extra High"];
const thinkingPicker = select("thinking-picker");
const thinkingTrigger = select("thinking-trigger");
let openPicker = null;
let preferredThinking = null;
const messageBar = document.querySelector(".message-bar");
const busy = new Set(["active", "queued", "preparing", "running", "stopping"]);
let conversation = null;
let projectScope = null;
let projectSource = null;
let projectSourceCursor = null;

const drafts = new Map();
let attachment = null;
let attachmentVersion = 0;
let readingAttachment = false;
let thumbnailURL = null;
let threadCursor = null;
let earlierTurns = [];
let earlierItems = [];
let timeline = null;
let timelineSlots = new Map();
const mediaCards = new Map();
let imageMode = false;
let textModeDraft = null;
let draftMode = false;
let draftPending = null;
let draftTimer;
let artPending = null;
let artCreateKey = null;
let imagePoll;
let imageVersion = 0;
const imageURLs = new Set();
let currentTurn = null;

let catalog = null;
let catalogFailed = false;
let submitting = false;
let pending = null;
let readVersion = 0;
const streams = new Map();
let searchDraft = null;
let approvedPreview = null;
let searchReceipt = null;
let cancellingSearch = false;
let researchReceipt = null;
let researchPending = null;
let stoppingResearch = false;
let researchVersion = 0;
const researchMode = select("deep-research");
const searchToggle = select("web-search");
let preferSearch = localStorage.getItem("fios-web-search") !== "off";
searchToggle.addEventListener("change", () => {
  preferSearch = searchToggle.checked;
  localStorage.setItem("fios-web-search", preferSearch ? "on" : "off");
  controls();
});

async function api(action, data = null, suffix = "") {
  const sendRequest = data === null ? window.fiosSidebar.readResponse : fetch;
  const response = await sendRequest("/api/v1/chat/" + action + suffix, data === null ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Chat-CSRF": csrf },
    body: JSON.stringify(data),
  });
  if (!response.ok) {
    const problem = await response.json();
    const error = new Error(problem.reason);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function report(error) {
  const messages = {
    quota: "A storage or search allowance was reached.",
    invalid_query: "Use a plain search query without routing commands.",
    search_unavailable: "Web search is unavailable.",
    search_busy: clusterBusy,
    search_stale: "Search settings changed. Preview the query again.",
    ledger_changed: "The service was restored. Reopen the conversation before retrying.",
    conversation_changed: "This conversation has changed. Reopen it before sending.",
    unqualified: clusterUnavailable,
    unavailable: clusterUnavailable,
    busy: clusterBusy,
    forbidden: "You don’t have permission to do that.",
    art_unavailable: clusterUnavailable,
    invalid_art_brief: "Shorten or revise the image prompt.",
    thinking_unavailable: "That thinking level is unavailable for this request.",
    too_large: "This message exceeds the size limit.",
    source_changed: "The Project source changed. Choose its current revision before sending.",
    research_edit_topic: "Edit the question to use a public research topic and remove private details.",
    research_unavailable: clusterUnavailable,
    research_busy: clusterBusy,
    research_capacity: clusterBusy,
    research_scope_changed: "Research settings changed. Review the refreshed scope before starting.",
  };
  statusLine.textContent = messages[error.message] ?? (error.status >= 500 ? clusterUnavailable : "Chat is temporarily unavailable.");
}

function chatIntent(prompt) {
  const text = prompt.trim();
  const asksResearch = /^(?:(?:please|i need you to|can you|could you)\s+)?(?:(?:run|start|do|conduct)\s+(?:a\s+)?)?(?:deep research|research)\b/i.test(text);
  const asksInventory = Boolean(inventoryControl) && /^(?:please\s+)?(?:(?:show|check|report|give me|what is|what's)\s+(?:me\s+)?(?:the\s+)?)?(?:fios\s+)?cluster\s+(?:status|health|capacity)\b/i.test(text);
  const coding = /(?:```|\b(?:python|javascript|typescript|sql|rust|swift|bash|terraform|hcl|stack trace|unit tests?|git diff|source code|refactor|compile error)\b)/i.test(text);
  const eventSubject = /\b(?:events?|concerts?|gigs?|shows?|festivals?|exhibitions?|live music|markets?|activities|things to (?:do|see)|what(?:['’]s|\s+is)\s+on|happening|going on|what\s+(?:can|should|could)\s+(?:i|we)\s+do)\b/i;
  const eventTime = /\b(?:today|tonight|tomorrow|upcoming|(?:this|next)\s+(?:weekend|week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b/i.test(text);
  // A trip and its question may occupy separate sentences. Look for time and
  // subject throughout the request, with explicit creative and coding exceptions.
  const localTask = /\b(?:fictional|hypothetical|make-believe)\b|^(?:please\s+)?(?:imagine|invent|roleplay|simulate|translate|rewrite)\b/i;
  const asksForArtifact = /\b(?:write|draft|generate|create|build|implement)\b[^.!?\n]{0,50}\b(?:story|poem|novel|script|code|query|function|test suite)\b/i;
  const eventSearch = eventTime && eventSubject.test(text) && !localTask.test(text) && !asksForArtifact.test(text);
  const search = eventSearch
    || /\b(?:search (?:the (?:internet|web)|online|for)|(?:live|web) search|look (?:it )?up|browse the web|check (?:online|the web)|latest|as of today|current (?:version|release|price|weather)|today['’]s(?!\s+(?:date|day)\b)|breaking news|(?:weather|forecast)\b.{0,60}\btoday)\b/i.test(text);
  const studio = catalog?.aliases?.coding;
  const reasoning = ["high", "extra-high"].includes(preferredThinking)
    && studio?.available && studio.thinking?.includes(preferredThinking);
  const automatic = preferredThinking === "low" || asksInventory || (!coding && !reasoning) ? "general-chat" : "coding";
  const wantsPair = /^(?:please\s+)?use (?:the )?(large moe|paired coding)\b/i.exec(text)?.[1]?.toLowerCase();
  const available = catalog?.aliases;
  let route = catalog?.rehearsal ? "large-moe"
    : wantsPair === "large moe" ? "large-moe" : wantsPair === "paired coding" ? "paired-coding" : automatic;
  const localContext = attachment || projectSource;
  const wantsInventory = !localContext && (asksInventory || inventoryControl?.checked === true);
  if (preferredThinking !== "low" && !catalog?.rehearsal && !wantsPair && search && preferSearch && !wantsInventory && !available?.[route]?.search) {
    route = ["general-chat", "coding"].find(model => available?.[model]?.available && available[model].search) ?? route;
  }
  const inventory = route === "general-chat" && wantsInventory;
  const wantsSearch = !localContext && search && !inventory && preferSearch;
  const searchBlocked = eventSearch && Boolean(localContext || inventory || !preferSearch);
  return {route, inventory, research: !localContext && (researchMode.checked || asksResearch),
    search: wantsSearch && available?.[route]?.search === true,
    eventSearch, searchBlocked,
    searchUnavailable: (wantsSearch || (eventSearch && !localContext && !inventory)) && !available?.[route]?.search};
}

function initialSearchQuery(prompt, eventSearch, now = new Date()) {
  let query = prompt.replace(/\s+/g, " ").trim();
  if (eventSearch) {
    query = query.replace(/\b(this|next)\s+weekend\b/gi, (_, relative) => {
      const saturday = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 12);
      const day = saturday.getDay();
      // This weekend includes today on Saturday and Sunday. Next weekend starts after today.
      const days = relative.toLowerCase() === "this" && day === 0 ? -1
        : relative.toLowerCase() === "next" && day === 6 ? 7 : 6 - day;
      saturday.setDate(saturday.getDate() + days);
      const sunday = new Date(saturday);
      sunday.setDate(sunday.getDate() + 1);
      const format = new Intl.DateTimeFormat("en-US", {month: "long", day: "numeric", year: "numeric"});
      return format.format(saturday) + " to " + format.format(sunday);
    });
  }
  return Array.from(query).slice(0, 128).join("");
}

function thinkingFor(intent, {useImage, useResearch, narration}) {
  if (useImage || !catalog) return {level: null, unavailable: false};
  const target = narration ? "coding" : intent.route;
  const levels = useResearch ? catalog.research?.thinking
    : !intent.search && !intent.inventory ? catalog.aliases[target]?.thinking : null;
  const effort = effortValues[thinkingLevel.valueAsNumber];
  if (effort === "low") {
    // The Mini has a qualified direct-answer profile without a reasoning-budget parameter.
    return {level: null, unavailable: useResearch || (!narration && intent.route !== "general-chat")};
  }
  if (levels?.includes(effort)) return {level: effort, unavailable: false};
  return {level: null, unavailable: effort !== "medium"};
}

function resizeComposer() {
  messageBar.classList.remove("multiline");
  if (promptBox.value && (promptBox.scrollHeight > 45 || promptBox.value.includes("\n"))) {
    messageBar.classList.add("multiline");
  }
}

function appendInlineReply(container, value, tableCell = false) {
  // Model output is text. Recognize only inline code, emphasis and table line breaks.
  const inline = /(\\[\\*_`])|`([^`\n]+)`|\*\*(?=\S)([^\n]+?)(?<=\S)\*\*|(?<!\w)__(?=\S)([^\n]+?)(?<=\S)__(?!\w)|(<br\s*\/?>)/gi;
  let cursor = 0;
  for (const token of value.matchAll(inline)) {
    container.append(value.slice(cursor, token.index));
    if (token[1]) container.append(token[1].slice(1));
    else if (token[5]) container.append(tableCell ? document.createElement("br") : token[5]);
    else {
      const element = document.createElement(token[2] !== undefined ? "code" : "strong");
      element.textContent = token[2] ?? token[3] ?? token[4];
      container.append(element);
    }
    cursor = token.index + token[0].length;
  }
  container.append(value.slice(cursor));
}

function tableCells(line) {
  const row = line.trim();
  const separators = [...row.matchAll(/\\.|(\|)/g)].filter(match => match[1]).map(match => match.index);
  if (!separators.length) return [];
  const boundaries = [-1, ...separators, row.length];
  if (separators[0] === 0) boundaries.shift();
  if (separators.at(-1) === row.length - 1) boundaries.pop();
  return boundaries.slice(1).map((end, column) =>
    row.slice(boundaries[column] + 1, end).trim().replace(/\\\|/g, "|"));
}

function listMarker(line) {
  return /^( *)(?:(\d{1,9})[.)]|[-+*])[ \t]+(\S.*)$/.exec(line);
}

function appendReplyList(container, lines, start, first, depth = 0) {
  const indent = first[1].length;
  const ordered = first[2] !== undefined;
  const list = document.createElement(ordered ? "ol" : "ul");
  list.className = "reply-list";
  if (ordered) list.start = Number(first[2]);
  let row = start;
  let item;
  while (row < lines.length) {
    const line = lines[row];
    if (!line.trim()) {
      let next = row + 1;
      while (next < lines.length && !lines[next].trim()) next++;
      const marker = listMarker(lines[next] ?? "");
      if (!marker || marker[1].length < indent) break;
      row = next;
      continue;
    }
    const marker = listMarker(line);
    const offset = line.length - line.trimStart().length;
    if (offset < indent) break;
    if (offset === indent) {
      if (!marker || (marker[2] !== undefined) !== ordered) break;
      item = document.createElement("li");
      appendInlineReply(item, marker[3]);
      list.append(item);
    } else if (marker && depth < 8) {
      row = appendReplyList(item, lines, row, marker, depth + 1);
      continue;
    } else {
      item.append(" ");
      appendInlineReply(item, line.trim());
    }
    row++;
  }
  container.append(list);
  return row;
}

function appendProse(container, value) {
  const lines = value.split("\n");
  const flush = (start, end) => {
    const prose = lines.slice(start, end).join("\n");
    if (!prose.trim()) return;
    const text = document.createElement("pre");
    text.className = "reply-prose";
    appendInlineReply(text, prose);
    container.append(text);
  };
  let start = 0;
  for (let row = 0; row < lines.length; row++) {
    const heading = /^ {0,3}(#{1,6})[ \t]+(.+?)\s*$/.exec(lines[row]);
    const divider = /^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$/.test(lines[row]);
    if (heading || divider) {
      flush(start, row);
      const element = document.createElement(heading ? "h" + heading[1].length : "hr");
      element.className = heading ? "reply-heading" : "reply-divider";
      if (heading) appendInlineReply(element, heading[2].replace(/[ \t]+#+$/, ""));
      container.append(element);
      start = row + 1;
      continue;
    }
    const marker = listMarker(lines[row]);
    if (marker && marker[1].length <= 3) {
      flush(start, row);
      start = appendReplyList(container, lines, row, marker);
      row = start - 1;
      continue;
    }
    if (row + 1 === lines.length) break;
    const headers = tableCells(lines[row]);
    const rules = tableCells(lines[row + 1]);
    if (!headers.length || headers.length > 32 || headers.length !== rules.length
        || !rules.every(rule => /^:?-{3,}:?$/.test(rule))) continue;
    flush(start, row);
    const wrapper = document.createElement("div");
    wrapper.className = "reply-table";
    wrapper.tabIndex = 0;
    const table = document.createElement("table");
    const head = table.createTHead().insertRow();
    const body = table.createTBody();
    const populate = (element, cells, heading = false) => {
      cells.forEach((text, column) => {
        const cell = document.createElement(heading ? "th" : "td");
        if (heading) cell.scope = "col";
        const alignment = rules[column];
        if (alignment.endsWith(":")) cell.dataset.align = alignment.startsWith(":") ? "center" : "right";
        appendInlineReply(cell, text, true);
        element.append(cell);
      });
    };
    populate(head, headers, true);
    row += 2;
    while (row < lines.length) {
      const cells = tableCells(lines[row]);
      if (cells.length !== headers.length) break;
      populate(body.insertRow(), cells);
      row++;
    }
    wrapper.append(table);
    container.append(wrapper);
    start = row;
    row--;
  }
  flush(start, lines.length);
}

function appendReply(container, reply) {
  const languages = {bash: "Bash", sh: "Shell", shell: "Shell", hcl: "HCL", terraform: "HCL",
    json: "JSON", python: "Python", py: "Python", js: "JavaScript", javascript: "JavaScript",
    ts: "TypeScript", yaml: "YAML", yml: "YAML", sql: "SQL"};
  const fences = /^ {0,3}(`{3,}|~{3,})([a-z0-9_+#.-]*)[^\S\n]*\n([\s\S]*?)^ {0,3}\1[^\S\n]*(?:\n|$)/gim;
  let offset = 0;
  for (const match of reply.matchAll(fences)) {
    appendProse(container, reply.slice(offset, match.index));
    offset = match.index + match[0].length;
    const language = match[2].toLowerCase();
    const source = match[3];
    const block = document.createElement("div");
    block.className = "code-card";
    const header = document.createElement("div");
    header.className = "code-card-header";
    const title = document.createElement("span");
    title.textContent = Object.hasOwn(languages, language) ? languages[language] : (language || "Code");
    const copy = document.createElement("button");
    copy.type = "button";
    copy.setAttribute("aria-label", "Copy " + title.textContent + " code");
    copy.title = "Copy code";
    const icon = document.createElement("span");
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = "⧉";
    copy.append(icon);
    const feedback = document.createElement("span");
    feedback.className = "code-copy-status";
    feedback.setAttribute("role", "status");
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(source);
        feedback.textContent = "Copied";
      } catch {
        feedback.textContent = "Copy failed. Select the code to copy it.";
      }
    });
    header.append(title, feedback, copy);
    const body = document.createElement("pre");
    const code = document.createElement("code");
    // Keep generated code inert. Highlight simple tokens using text nodes only.
    const tokens = /("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')([ \t]*:)?|(#[^\n]*|\/\/[^\n]*)|\b(\d+(?:\.\d+)?|true|false|null)\b|\b(resource|provider|terraform|variable|output|def|class|return|import|from|const|let|function|if|else|for|in|then|fi|export|set)\b/g;
    let cursor = 0;
    for (const token of source.matchAll(tokens)) {
      code.append(document.createTextNode(source.slice(cursor, token.index)));
      const span = document.createElement("span");
      span.className = token[2] ? "code-key" : token[1] ? "code-string" : token[3] ? "code-comment"
        : token[4] ? "code-number" : "code-keyword";
      span.textContent = token[1] ?? token[0];
      code.append(span);
      if (token[2]) code.append(document.createTextNode(token[2]));
      cursor = token.index + token[0].length;
    }
    code.append(document.createTextNode(source.slice(cursor)));
    body.append(code);
    block.append(header, body);
    container.append(block);
  }
  appendProse(container, reply.slice(offset));
}

function wantsImage(text) {
  if (text === textModeDraft) return false;
  return imageMode || /^(?:please\s+)?(?:draw|illustrate|paint)\s+(?:a|an|the|my|our|(?:this|that)\s+(?:scene|character|location|map|portrait))\b/i.test(text.trim())
    || /^(?:please\s+)?(?:create|generate|render|make)\s+(?:me\s+)?(?:a|an|the)\s+(?:image|picture|illustration|portrait|map)\b/i.test(text.trim());
}

function narrationMode(text) {
  if (!["campaign", "general"].includes(projectScope?.kind)) return null;
  if (draftMode) return "session";
  const request = /^(?:(?:please|i want to|i need you to|can you|could you)\s+)?(?:create|draft|write|plan|outline)\s+(?:(?:a|an|the|my|our|next|d&d|dungeons (?:and|&) dragons)\s+)*(session|one[- ]shot|campaign|scene)\b/i.exec(text.trim());
  if (!request) {
    const recentDraft = timeline?.at(-1);
    const followUp = /^(?:continue|role[- ]?play|narrate|we (?:ask|choose|tell|go|take|offer|follow|try)|the party (?:asks|chooses|takes|goes))\b/i;
    const specialistEffort = preferredThinking === null || preferredThinking === "medium";
    return catalog?.campaign_narration && specialistEffort && recentDraft?.kind === "draft"
      && followUp.test(text.trim()) ? "dialogue" : null;
  }
  // A general Project may also contain work sessions and marketing campaigns.
  if (projectScope.kind === "general" && !/\b(?:d&d|dungeons (?:and|&) dragons|one[- ]shot)\b/i.test(text)) return null;
  const mode = request[1].toLowerCase();
  return mode === "scene" ? "session" : mode.replace(" ", "-");
}

function controls() {
  const research = catalog?.research;
  const intent = chatIntent(promptBox.value);
  const useImage = wantsImage(promptBox.value);
  const narration = !useImage && !researchMode.checked && narrationMode(promptBox.value);
  const useResearch = !useImage && !narration && intent.research;
  const defaultEffort = useResearch ? (research?.default_thinking ?? "medium")
    : narration || intent.route !== "general-chat" ? "medium" : "low";
  const effort = preferredThinking ?? defaultEffort;
  thinkingLevel.value = String(effortValues.indexOf(effort));
  thinkingControl.render();
  const thinking = thinkingFor(intent, {useImage, useResearch, narration});
  select("chat-art-settings").hidden = !useImage;
  select("chat-draft-dismiss").hidden = !draftMode;
  const sendLabel = useImage ? "Generate" : narration ? "Draft"
    : useResearch ? "Start research" : intent.search ? "Review web search" : "Send";
  select("send-label").textContent = sendLabel;
  select("send").setAttribute("aria-label", useImage ? "Generate image" : sendLabel);
  if (inventoryControl) inventoryControl.disabled = intent.route !== "general-chat" || useResearch;
  const searchInProgress = Boolean(searchDraft || searchReceipt);
  const locked = submitting || searchInProgress || Boolean(researchReceipt);
  select("research-option").hidden = !research && !useResearch;
  researchMode.disabled = locked || busy.has(currentTurn?.state);
  const canSearch = useResearch ? Boolean(research?.available)
    : Boolean(catalog?.aliases[intent.route]?.search);
  searchToggle.disabled = locked || !canSearch;
  searchToggle.checked = preferSearch && canSearch;
  select("search-availability").hidden = !catalog || canSearch;
  promptBox.disabled = locked;
  const disclosure = select("research-disclosure");
  disclosure.hidden = !useResearch;
  if (useResearch) {
    const limits = research?.limits;
    let message = "Deep Research is unavailable.";
    if (research?.available && !searchToggle.checked) {
      message = "Turn on Web search to start research.";
    } else if (research?.available && research.revision && limits) {
      const recipients = [research.provider, research.upstream].filter(Boolean).join(" and ");
      message = "Deep Research uses public search terms and reads public pages. Search provider: " + recipients + ".";
      if (research.reason === "waiting_capacity" && promptBox.value.trim()) message += " " + clusterBusy;
    }
    if (disclosure.textContent !== message) disclosure.textContent = message;
  }
  const canSend = !catalogFailed && (useImage || narration || (useResearch ? searchToggle.checked && research?.available &&
      Boolean(research.revision) && research.reason !== "waiting_capacity"
    : catalog?.aliases[intent.route]?.available && !intent.searchUnavailable && !intent.searchBlocked));
  thinkingPicker.hidden = useImage;
  select("chat-create-image").setAttribute("aria-pressed", String(useImage));
  select("chat-text-mode").hidden = !useImage;
  for (const control of imageControls) control.trigger.disabled = locked;
  if (openPicker && (locked || openPicker.trigger.closest("[hidden]"))) openPicker.close();
  thinkingTrigger.disabled = locked;
  const thinkingStatus = select("thinking-status");
  const explainEffort = Boolean(promptBox.value.trim() && canSend && thinking.unavailable);
  thinkingStatus.hidden = !explainEffort;
  thinkingStatus.textContent = explainEffort
    ? (useResearch && effort === "low" ? "Deep Research requires a Studio. Choose a higher thinking level to continue."
       : effortLabels[thinkingLevel.valueAsNumber] + " thinking is unavailable for this request.") : "";
  select("send").disabled = locked || busy.has(currentTurn?.state) || !canSend || thinking.unavailable || readingAttachment || Boolean(attachment?.photo);
  const showOutage = catalogFailed ? Boolean(promptBox.value.trim())
    : catalog && !canSend && !useResearch && !useImage && (inventoryControl || promptBox.value.trim());
  select("chat-capacity").hidden = !showOutage;
  select("chat-capacity").textContent = intent.searchUnavailable && !catalogFailed
    ? "Live web search is unavailable. Your draft stays here."
    : intent.searchBlocked && !catalogFailed
    ? (!preferSearch ? "Turn on Web Search to get current event listings. Your draft stays here."
       : "Remove the attachment, Project source, or cluster status to review a public search query.")
    : !inventoryControl || catalogFailed ? clusterUnavailable
    : intent.route === "general-chat" ? "Mini chat is unavailable. Your draft stays here."
    : intent.route === "coding" ? "Studio coding is unavailable. Your draft stays here."
    : "Paired Studio inference is unavailable. Your draft stays here.";
  select("stop").disabled = submitting || !busy.has(currentTurn?.state) || currentTurn?.state === "stopping";
  if (searchReceipt) select("stop").disabled = cancellingSearch;
  if (researchReceipt) select("stop").disabled = submitting || stoppingResearch;
  select("stop").hidden = !busy.has(currentTurn?.state) && !searchReceipt && !researchReceipt;
  select("delete").disabled = submitting || conversation === null;
  resizeComposer();
}

async function loadCatalog() {

  try {
    catalog = await api("catalog");
    catalogFailed = false;
  } catch {
    // A stale catalog cannot confirm that a new request can be admitted.
    catalogFailed = true;
    controls();
    return;
  }
  controls();
}

function loadHistory() {
  return window.fiosSidebar.refreshChats();
}

async function readThread(id = conversation) {
  if (!id) return;
  const revision = ++readVersion;
  const data = await api("conversation", null, "/" + id);
  if (conversation !== id || revision !== readVersion) return;
  const page = data.workspace === 1 ? await api("workspace", null, "/" + id) : null;
  if (conversation !== id || revision !== readVersion) return;
  const wasBusy = busy.has(currentTurn?.state);
  titles.textContent = data.title;
  showProject(data.project);
  const followLatest = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 64;
  const scrollPosition = transcript.scrollTop;
  thread.replaceChildren();
  timelineSlots = new Map();
  if (page) {
    const recent = new Set(page.items.map(item => item.id));
    timeline = [...earlierItems.filter(item => !recent.has(item.id)), ...page.items];
    if (!earlierItems.length) threadCursor = page.before;
  } else {
    timeline = null;
    if (!earlierTurns.length) threadCursor = data.before;
  }
  select("older-turns").hidden = !threadCursor;
  const recent = new Set(data.turns.map(turn => turn.job));
  const renderItems = timeline ?? [...earlierTurns.filter(turn => !recent.has(turn.job)), ...data.turns]
    .map(turn => ({kind: "turn", turn}));
  for (const item of renderItems) {
    if (item.kind !== "turn") {
      const slot = document.createElement("div");
      timelineSlots.set(item.id, slot);
      if (mediaCards.has(item.id)) slot.append(mediaCards.get(item.id));
      thread.append(slot);
      continue;
    }
    const turn = item.turn;
    for (const [label, value] of [["You", turn.prompt], ["fios", turn.answer]]) {
      if (!value) continue;
      const entry = document.createElement("article");
      entry.dataset.job = turn.job;
      if (label === "You") entry.className = "user-message";
      if (label === "fios" && ["completed", "succeeded"].includes(turn.state)) {
        entry.dataset.publication = "approved";
      }
      entry.setAttribute("aria-label", label === "You" ? "Your message" : "Assistant response");
      const text = document.createElement(label === "You" ? "pre" : "div");
      if (label === "You") text.textContent = value;
      else appendReply(text, value);
      entry.append(text);
      if (label === "fios" && turn.sources?.length) {
        const evidence = document.createElement("ul");
        evidence.setAttribute("aria-label", turn.sources.some((source) => source.kind)
          ? "Research sources" : "Search excerpts");
        for (const source of turn.sources) {
          const item = document.createElement("li");
          const link = document.createElement("a");
          // Persisted citations are checked on read. Keep navigation HTTPS-only at the DOM boundary.
          try {
            const url = new URL(source.url);
            if (url.protocol === "https:" && !url.username && !url.password) {
              link.href = url.href;
              link.rel = "noreferrer noopener";
              link.target = "_blank";
            }
          } catch { /* An invalid address has no navigation target. */ }
          link.textContent = "[" + source.id + "] " + source.title;
          const dates = " · Retrieved " + source.retrieved +
            (source.published ? " · Published " + source.published : "");
          const attribution = source.provider ? " · " + source.provider + " · " + source.license : "";
          const disclosure = document.createElement("details");
          const summary = document.createElement("summary");
          const excerpt = document.createElement("blockquote");
          summary.textContent = source.kind === "page" ? "Read page passage"
            : source.kind === "snippet" ? "Read search excerpt" : "Read excerpt";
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
  transcript.scrollTop = followLatest ? transcript.scrollHeight : scrollPosition;
  const drafts = timeline
    ? timeline.filter(item => item.kind === "draft").map(item => ({job: item.id, mode: item.mode}))
    : data.drafts ?? [];
  if (drafts.length) readDrafts(id, drafts);
  if (timeline?.some(item => item.kind === "image")) readImages(id).catch(reportImage);
  currentTurn = data.turns.at(-1) ?? null;
  if (currentTurn) {
    const states = { active: "Waiting for a worker", preparing: "Preparing model",
      running: "Generating", stopping: "Stopping", cancelled: "Stopped", denied: "Withheld",
      failed: "Interrupted", expired: "Expired", interrupted: "Interrupted",
      completed: "Completed", succeeded: "Completed" };
    const interrupted = ["failed", "expired", "interrupted"].includes(currentTurn.state);
    const display = interrupted && !inventoryControl ? clusterUnavailable : states[currentTurn.state] ?? "Waiting";
    const revisionText = currentTurn.revision ? " · " + currentTurn.revision.slice(0, 12) : "";
    const usage = ["input", "output"].map((name) => {
      const count = currentTurn.usage?.[name];
      return name + " " + (count?.value ?? "unknown");
    }).join(" · ");
    statusLine.textContent = inventoryControl ? display + revisionText +
      (currentTurn.usage ? " · " + usage : "") : display;
  }
  controls();
  if (wasBusy && !busy.has(currentTurn?.state)) await loadHistory();
}

async function streamTurn(id, job) {
  const controller = new AbortController();
  streams.set(id, controller);
  let sequence = 0;
  let reply = "";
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
        // Keep the native stream attached during same-page navigation.
        if (controller.signal.aborted) return;
        if (conversation !== id || currentTurn?.job !== job) continue;
        if (event.type === "state" && event.state === "running") {
          statusLine.textContent = "Generating";
        } else if (event.type === "text") {
          let answer = select("incoming-answer");
          if (!answer) {
            answer = document.createElement("article");
            answer.setAttribute("aria-label", "Assistant response");
            answer.id = "incoming-answer";
            thread.append(answer);
          }
          reply += event.text;
          answer.replaceChildren();
          appendReply(answer, reply);
        }
      }
    }
    if (conversation === id) await readThread(id);
    else await loadHistory();
  } catch (error) {
    if (!controller.signal.aborted && conversation === id) report(error);
  } finally {
    if (streams.get(id) === controller) streams.delete(id);
  }
}

async function openConversation(id) {
  if (submitting || searchReceipt || researchReceipt) return;
  ++readVersion;
  if (promptBox.value || attachment) drafts.set(conversation, {prompt: promptBox.value, attachment});
  else drafts.delete(conversation);
  conversation = id;
  if (!id) preferredThinking = null;
  showProject(null);
  clearProjectSource();
  promptBox.value = drafts.get(id)?.prompt ?? "";
  setAttachment(drafts.get(id)?.attachment ?? null);
  threadCursor = null;
  earlierTurns = [];
  earlierItems = [];
  timeline = null;
  timelineSlots = new Map();
  mediaCards.clear();
  imageMode = false;
  textModeDraft = null;
  draftMode = false;
  draftPending = null;
  clearTimeout(draftTimer);
  select("chat-draft-results").replaceChildren();
  select("chat-draft-results").hidden = true;
  artPending = null;
  artCreateKey = null;
  clearImages();
  select("older-turns").hidden = true;
  currentTurn = null;
  pending = null;
  researchPending = null;
  searchDraft = null;
  approvedPreview = null;
  select("search-preview").hidden = true;
  thread.replaceChildren();
  statusLine.textContent = "";
  titles.textContent = "New Chat";
  controls();
  if (id) {
    await readThread(id);
    if (!timeline && catalog?.projects === true) readImages(id).catch(reportImage);
  }
  if (id && catalog?.research && conversation === id && !researchReceipt) {
    const observed = researchVersion;
    try {
      const recovered = await api("research-status", { id, key: null });
      if (conversation === id && observed === researchVersion && activeResearch.has(recovered.state)) {
        rememberResearch({ id, key: recovered.key ?? null });
        await showResearch(recovered);
      }
    } catch (error) {
      if (error.status !== 404) throw error;
    }
  }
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
    const intent = chatIntent(promptBox.value);
    if (wantsImage(promptBox.value)) {
      if (attachment || projectSource || researchMode.checked) {
        statusLine.textContent = "Remove the attachment or Deep Research choice before generating an image.";
        return;
      }
      await createImage();
      return;
    }
    const narration = !researchMode.checked && narrationMode(promptBox.value);
    if (narration) {
      if (attachment) {
        statusLine.textContent = "Use a saved Project entry for a campaign draft. Remove the attached file to continue.";
        return;
      }
      await startDraft(narration, thinkingFor(intent, {narration}).level);
      return;
    }
    if (intent.research) {
      await startResearch();
      return;
    }
    if (projectSource && researchMode.checked) {
      statusLine.textContent = "Remove the Project source to start Deep Research.";
      return;
    }
    if (attachment && (researchMode.checked || new TextEncoder().encode(
      "User request:\n" + promptBox.value + "\n\nAttached text (data):\n" + attachment.text
    ).length > 16384)) {
      statusLine.textContent = researchMode.checked
        ? "Remove the attachment to start Deep Research."
        : "The message and attachment together exceed 16 KiB.";
      return;
    }
    if (!pending) pending = { createKey: key(), key: key(), prompt: promptBox.value,
      alias: intent.route, inventory: intent.inventory, search: intent.search, eventSearch: intent.eventSearch,
      incarnation: catalog.incarnation, parent: currentTurn?.job ?? null, attachment: attachment?.text,
      source: projectSource ?? undefined, thinking: thinkingFor(intent, {}).level ?? undefined };
    if (!conversation) {
      const created = await api("create", { key: pending.createKey });
      conversation = created.id;
      history.replaceState(null, "", "#" + conversation);
    }
    const { key: requestKey, prompt, alias: selectedModel, incarnation, parent, inventory } = pending;
    if (pending.search) {
      approvedPreview = null;
      searchDraft = { id: conversation, key: requestKey, prompt, alias: selectedModel, incarnation, parent };
      select("search-query").value = initialSearchQuery(prompt, pending.eventSearch);
      select("search-recipient").textContent = "Checking the search query…";
      select("search-confirm").textContent = "Review search query";
      select("search-preview").hidden = false;
      pending = null;
      select("search-query").focus();
      return;
    }
    const turn = await api("submit", { id: conversation, key: requestKey, prompt,
      alias: selectedModel, incarnation, parent, inventory, attachment: pending.attachment,
      source: pending.source, thinking: pending.thinking });
    currentTurn = { job: turn.job, state: "active" };
    pending = null;
    promptBox.value = "";
    setAttachment(null);
    clearProjectSource();
    await readThread();
    if (busy.has(currentTurn?.state)) streamTurn(conversation, turn.job);
    await loadHistory();
  } catch (error) {
    if (["quota", "ledger_changed", "conversation_changed", "unqualified", "too_large", "source_changed"].includes(error.message)) {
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

async function prepareSearch() {
  const query = select("search-query").value;
  const draft = searchDraft;
  const result = await api("search-preview", { ...draft, query });
  if (searchDraft !== draft || select("search-query").value !== query) return;
  approvedPreview = result;
  select("search-recipient").textContent =
    "Send “" + result.query + "” to " + result.recipients.join(", ") + "?";
  select("search-confirm").textContent = "Confirm and search";
}

select("search-preview").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!searchDraft || submitting) return;
  submitting = true;
  select("search-confirm").disabled = true;
  select("search-query").disabled = true;
  select("search-decline").disabled = true;
  try {
    if (!approvedPreview) {
      searchDraft.key = key();
      await prepareSearch();
      return;
    }
    searchReceipt = { id: conversation, receipt: approvedPreview.id };
    sessionStorage.setItem("fios-search-receipt", JSON.stringify(searchReceipt));
    searchDraft = null;
    approvedPreview = null;
    select("search-preview").hidden = true;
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

const researchStates = {
  planning: "Planning research",
  retrieving: "Retrieving sources",
  evaluating: "Evaluating evidence",
  synthesizing: "Writing the report",
  published: "Research report ready",
  insufficient: "The sources did not provide enough evidence",
  cancelled: "Research stopped",
  expired: "The research deadline elapsed",
  indeterminate: "Research interrupted. Delivery of a request could not be confirmed.",
  unavailable: "A research dependency is unavailable",
  exhausted: "The research allowance was reached",
  stale: "Research settings or the conversation changed",
  withheld: "The research report was withheld",
};
const activeResearch = new Set(["planning", "retrieving", "evaluating", "synthesizing"]);

function rememberResearch(receipt) {
  researchVersion++;
  researchReceipt = receipt;
  if (receipt) {
    // The opaque coordinates allow reconnect after response loss without storing the question.
    sessionStorage.setItem("fios-research-receipt", JSON.stringify(receipt));
  } else {
    sessionStorage.removeItem("fios-research-receipt");
    stoppingResearch = false;
  }
}

function savedResearch() {
  try {
    const value = JSON.parse(sessionStorage.getItem("fios-research-receipt"));
    if (value && /^[0-9a-f]{32}$/.test(value.id) &&
        (value.key === null || /^[0-9a-f]{32}$/.test(value.key))) return value;
  } catch { /* Ignore an obsolete or unreadable browser receipt. */ }
  return null;
}

function renderResearchSources(sources) {
  const list = select("research-sources");
  const labels = { evaluating: "Evaluating", selected: "Selected", discarded: "Discarded" };
  const rows = sources.slice(0, 15).map((source) => [
    source.id, source.title, labels[source.state],
  ]);
  const signature = JSON.stringify(rows);
  if (list.dataset.rendered !== signature) {
    list.replaceChildren();
    for (const [id, title, state] of rows) {
      const item = document.createElement("li");
      item.dataset.source = id;
      item.textContent = title + " · " + state;
      list.append(item);
    }
    list.dataset.rendered = signature;
  }
  select("research-progress").hidden = rows.length === 0;
}

function renderResearchRemaining(remaining) {
  const line = select("research-remaining");
  line.hidden = !remaining;
  if (remaining) {
    const { searches, reads, seconds } = remaining;
    line.textContent = searches + " searches, " + reads + " page reads, " + seconds + " seconds remaining";
  }
}

async function startResearch() {
  pending = null;
  const intent = { prompt: promptBox.value, incarnation: catalog.incarnation,
    parent: currentTurn?.job ?? null, revision: catalog.research.revision,
    thinking: thinkingFor({}, {useResearch: true}).level ?? undefined };
  if (!researchPending || Object.entries(intent).some(([field, value]) => researchPending[field] !== value)) {
    researchPending = { ...intent, createKey: key(), key: key() };
  }
  const { createKey, ...request } = researchPending;
  if (!conversation) {
    conversation = (await api("create", { key: createKey })).id;
    history.replaceState(null, "", "#" + conversation);
  }
  rememberResearch({ id: conversation, key: request.key });
  statusLine.textContent = "Starting research";
  try {
    const result = await api("research-start", { id: conversation, ...request });
    researchPending = null;
    promptBox.value = "";
    await showResearch(result);
  } catch (error) {
    const refused = (error.status >= 400 && error.status < 500) ||
      ["research_unavailable", "research_capacity"].includes(error.message);
    if (refused) {
      researchPending = null;
      rememberResearch(null);
      if (error.status === 409) await loadCatalog();
      report(error);
    } else {
      statusLine.textContent = "Waiting for research start confirmation";
    }
  }
}

async function showResearch(result) {
  const receipt = researchReceipt;
  const id = receipt?.id;
  if (!id) return;
  const running = activeResearch.has(result.state);
  if (running && researchPending) {
    researchPending = null;
    promptBox.value = "";
  }
  renderResearchSources(running ? result.sources ?? [] : []);
  renderResearchRemaining(running ? result.remaining : null);
  let label = researchStates[result.state] ?? "Waiting for research status";
  if (result.state === "unavailable" && result.reason === "research_capacity") {
    label = clusterUnavailable;
  }
  if (!running) {
    if (result.state === "published") {
      researchPending = null;
      promptBox.value = "";
      // Keep the receipt until the browser has fetched the committed turn.
      await readThread(id);
      await loadHistory();
    }
    if (researchReceipt !== receipt) return;
    rememberResearch(null);
  }
  if (conversation === id && statusLine.textContent !== label) statusLine.textContent = label;
  controls();
}

async function updateResearch() {
  const receipt = researchReceipt;
  const version = researchVersion;
  try {
    const status = await api("research-status", receipt);
    if (version !== researchVersion || stoppingResearch) return;
    await showResearch(status);
  } catch (error) {
    if (version !== researchVersion || stoppingResearch) return;
    if (error.status !== 404) throw error;
    rememberResearch(null);
    renderResearchSources([]);
    renderResearchRemaining(null);
    controls();
    statusLine.textContent = "The research run could not be confirmed.";
  }
}

async function showSearch(result) {
  if (!searchReceipt) return;
  const {id} = searchReceipt;
  const states = { claimed: "Searching", answering: "Generating a cited answer",
    cancelled: "Stopped", empty: "Web search didn’t find enough relevant information to answer.",
    unavailable: "Web search is temporarily unavailable. You can retry from your draft.",
    quota: "Search allowance reached", expired: "Search confirmation expired", stale: "Search confirmation is no longer valid",
    previewed: "Search was not confirmed", indeterminate: "Search delivery is unknown",
    withheld: "Search answer withheld", published: "Search answer ready" };

  let state = result.state;
  if (!["claimed", "answering"].includes(state)) {
    searchReceipt = null;
    cancellingSearch = false;
    sessionStorage.removeItem("fios-search-receipt");
    if (state === "published") {
      const draft = promptBox.value;
      await readThread(id);
      if (conversation !== id || searchReceipt) return;
      if (!currentTurn?.sources?.length
          && currentTurn?.answer?.trim() === "The search excerpts do not provide enough evidence.") {
        state = "empty";
      } else if (promptBox.value === draft) {
        promptBox.value = "";
      }
      await loadHistory();
    }
  }
  statusLine.textContent = states[state] ?? "Waiting for search";
  controls();
}

select("stop").addEventListener("click", async () => {
  try {
    if (researchReceipt) {
      const receipt = researchReceipt;
      // Ignore any status read that started before Stop.
      researchVersion++;
      stoppingResearch = true;
      controls();
      try {
        await showResearch(await api("research-stop", receipt));
      } catch {
        statusLine.textContent = "Waiting for cancellation confirmation";
      } finally {
        stoppingResearch = false;
        controls();
      }
      return;
    }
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
    streams.get(conversation)?.abort();
    await readThread();
  } catch (error) { report(error); }
});

select("delete").addEventListener("click", async () => {
  if (!conversation || !confirm('Delete "' + titles.textContent + '"?')) return;
  try {
    await api("delete", { id: conversation });
    if (researchReceipt?.id === conversation) {
      rememberResearch(null);
      renderResearchSources([]);
      renderResearchRemaining(null);
    }
    promptBox.value = "";
    setAttachment(null);
    drafts.delete(conversation);
    history.replaceState(null, "", location.pathname);
    await openConversation(null);
    await loadHistory();
  } catch (error) { report(error); }
});

function navigate(id, push = true) {
  if (submitting || searchReceipt || researchReceipt) return;
  if (push) history.pushState(null, "", location.pathname + (id ? "#" + id : ""));
  if (narrow.matches) setNavigation(false);
  openConversation(id).catch(report);
}

document.addEventListener("fios-open-chat", event => {
  event.preventDefault();
  navigate(event.detail);
});

function linkedConversation() {
  return /^#[a-f0-9]{32}$/.test(location.hash) ? location.hash.slice(1) : null;
}

const workspace = document.querySelector(".chat-workspace");
const navigation = select("chat-navigation");
const narrow = matchMedia("(max-width: 48rem)");
function setNavigation(open) {
  workspace.classList.toggle("nav-open", narrow.matches && open);
  workspace.classList.toggle("nav-collapsed", !narrow.matches && !open);
  navigation.setAttribute("aria-expanded", String(open));
}
setNavigation(!narrow.matches);
narrow.addEventListener("change", () => setNavigation(!narrow.matches));
navigation.addEventListener("click", () => setNavigation(navigation.getAttribute("aria-expanded") !== "true"));

const plus = select("chat-plus");
const tools = select("chat-tools");
function setTools(open) {
  tools.hidden = !open;
  plus.setAttribute("aria-expanded", String(open));
  if (open) tools.querySelector("button").focus();
  else if (inventoryControl) select("chat-tool-settings").open = false;
}
plus.addEventListener("click", () => setTools(tools.hidden));
tools.addEventListener("keydown", event => {
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) || event.target.matches("select")) return;
  const focusable = [...tools.querySelectorAll("a,button,input,select,summary")]
    .filter(element => element.getClientRects().length && !element.disabled);
  if (!focusable.length) return;
  event.preventDefault();
  const current = focusable.indexOf(document.activeElement);
  const delta = event.key === "ArrowUp" ? -1 : 1;
  const next = event.key === "Home" ? 0 : event.key === "End" ? focusable.length - 1
    : (current + delta + focusable.length) % focusable.length;
  focusable[next].focus();
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (openPicker) {
    const trigger = openPicker.trigger;
    openPicker.close();
    trigger.focus();
  } else if (!tools.hidden) {
    setTools(false);
    plus.focus();
  } else if (workspace.classList.contains("nav-open")) {
    setNavigation(false);
    navigation.focus();
  }
});
document.addEventListener("pointerdown", (event) => {
  if (openPicker && !openPicker.root.contains(event.target)) openPicker.close();
  if (!tools.contains(event.target) && event.target !== plus) setTools(false);
});
promptBox.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    select("composer").requestSubmit();
  }
});
window.addEventListener("popstate", () => navigate(linkedConversation(), false));
select("new").addEventListener("click", (event) => {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  // Keep the in-tab drafts and active request when opening the blank composer.
  event.preventDefault();
  navigate(null);
  promptBox.focus();
});
promptBox.addEventListener("input", () => {
  if (promptBox.value !== textModeDraft) textModeDraft = null;
  pending = null;
  artPending = null;
  draftPending = null;
  controls();
});
// All three composer pickers use a native range for touch and keyboard input.
function createPicker(trigger, name, labels, onInput) {
  const root = trigger.closest(".composer-picker");
  const panel = select(trigger.getAttribute("aria-controls"));
  const range = panel.querySelector("input");
  const output = panel.querySelector("output");
  function render() {
    const label = labels[range.valueAsNumber];
    trigger.value = label;
    trigger.textContent = panel.hidden ? label : name;
    trigger.setAttribute("aria-label", name + ", " + label);
    range.setAttribute("aria-valuetext", label);
    output.value = label;
    range.style.setProperty("--fill", (range.valueAsNumber * 100 / (labels.length - 1)) + "%");
  }
  function close() {
    panel.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
    if (openPicker === picker) openPicker = null;
    render();
  }
  const picker = {root, trigger, render, close};
  root.addEventListener("pointerdown", () => root.classList.add("pointer-focus"));
  root.addEventListener("keydown", () => root.classList.remove("pointer-focus"));
  trigger.addEventListener("pointerdown", event => {
    // Safari can blur the active range before a second click reaches the button.
    if (openPicker === picker) event.preventDefault();
  });
  trigger.addEventListener("click", () => {
    if (openPicker === picker) {
      close();
      trigger.focus();
      return;
    }
    openPicker?.close();
    setTools(false);
    openPicker = picker;
    panel.hidden = false;
    trigger.setAttribute("aria-expanded", "true");
    render();
    range.focus();
  });
  root.addEventListener("focusout", event => {
    if (!root.contains(event.relatedTarget)) {
      root.classList.remove("pointer-focus");
      if (openPicker === picker) close();
    }
  });
  range.addEventListener("input", () => { render(); onInput(); });
  render();
  return picker;
}
function selectThinking() {
  preferredThinking = effortValues[thinkingLevel.valueAsNumber];
  pending = null;
  draftPending = null;
  controls();
}
const thinkingControl = createPicker(thinkingTrigger, "Thinking Effort", effortLabels, selectThinking);
// A click on the already-displayed Low setting is an explicit choice too.
thinkingLevel.addEventListener("click", selectThinking);
thinkingLevel.addEventListener("keydown", event => {
  if (event.key === "Enter") {
    event.preventDefault();
    selectThinking();
    thinkingControl.close();
    thinkingTrigger.focus();
  }
});
const imageControls = [
  createPicker(select("chat-art-ratio"), "Aspect", ["9:16", "3:4", "1:1", "4:3", "16:9"], () => { artPending = null; }),
  createPicker(select("chat-art-resolution"), "Resolution", ["Low", "Medium", "High"], () => { artPending = null; }),
];
window.addEventListener("resize", resizeComposer);
inventoryControl?.addEventListener("change", controls);
researchMode.addEventListener("change", controls);

select("older-turns").addEventListener("click", async () => {
  const id = conversation;
  const cursor = threadCursor;
  if (!id || !cursor) return;
  try {
    const page = await api(timeline ? "workspace" : "conversation", null, "/" + id + "?before=" + cursor);
    if (conversation !== id || threadCursor !== cursor) return;
    const height = transcript.scrollHeight;
    const top = transcript.scrollTop;
    if (timeline) earlierItems = [...page.items, ...earlierItems];
    else earlierTurns = [...page.turns, ...earlierTurns];
    threadCursor = page.before;
    await readThread(id);
    if (conversation === id) transcript.scrollTop = top + transcript.scrollHeight - height;
  } catch (error) { report(error); }
});
const fileInput = select("attachment");
const textSuffixes = ".txt,.md,.py,.js,.mjs,.ts,.tsx,.jsx,.json,.yaml,.yml,.toml,.sql,.sh,.css,.html,.swift,.rs,.go,.c,.h,.cpp,.java";
const photoTypes = ["image/jpeg", "image/png", "image/webp"];
fileInput.accept = [textSuffixes, ...photoTypes].join(",");

function setAttachment(next) {
  ++attachmentVersion;
  readingAttachment = false;
  attachment = next;
  const image = select("attachment-photo");
  image.removeAttribute("src");
  if (thumbnailURL) URL.revokeObjectURL(thumbnailURL);
  thumbnailURL = next?.photo ? URL.createObjectURL(next.photo) : null;
  if (thumbnailURL) image.src = thumbnailURL;
  image.hidden = !thumbnailURL;
  select("attachment-preview").hidden = !next;
  select("attachment-details").open = false;
  select("attachment-details").hidden = Boolean(thumbnailURL);
  select("attachment-photo-name").hidden = !thumbnailURL;
  select("attachment-photo-name").textContent = thumbnailURL ? next.name : "";
  select("attachment-name").textContent = next?.name ?? "";
  select("attachment-text").textContent = next?.text ?? "";
  select("attachment-mini").hidden = Boolean(thumbnailURL);
  select("attachment-mini").textContent = next?.text?.trimStart().slice(0, 180) ?? "";
  select("attachment-caption").textContent = next?.photo
    ? "Preview only · Use Project photo tools to edit this image."
    : next ? next.size + " bytes" : "";
}
select("attach-text").addEventListener("click", () => {
  setTools(false);
  fileInput.click();
});
select("attachment-remove").addEventListener("click", () => {
  setAttachment(null);
  pending = null;
  controls();
  promptBox.focus();
});

async function attachFile(file) {
  const version = ++attachmentVersion;
  readingAttachment = true;
  controls();
  try {
    const name = file.name.split(/[/\\]/).pop();
    let next;
    if (photoTypes.includes(file.type)) {
      if (!file.size || file.size > 12 * 1024 * 1024) throw new Error("Choose an image up to 12 MiB.");
      // Decode locally before replacing a valid attachment with a broken photo.
      const url = URL.createObjectURL(file);
      try {
        const probe = new Image();
        probe.src = url;
        await probe.decode();
      } catch {
        throw new Error("This image could not be opened.");
      } finally { URL.revokeObjectURL(url); }
      next = {name, photo: file};
    } else {
      const suffix = name.slice(name.lastIndexOf(".")).toLowerCase();
      if (!textSuffixes.split(",").includes(suffix)) throw new Error("Choose a text or source file, or a PNG, JPEG or WebP image.");
      if (!file.size || file.size > 16384) throw new Error("Choose a nonempty text file up to 16 KiB.");
      const text = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
      if (!text.trim() || text.includes("\0")) throw new TypeError();
      next = {name, size: file.size, text};
    }
    if (version !== attachmentVersion) return;
    clearProjectSource();
    setAttachment(next);
    pending = null;
    statusLine.textContent = "";
    promptBox.focus();
  } catch (error) {
    if (version === attachmentVersion) statusLine.textContent = error instanceof TypeError
      ? "Choose a UTF-8 text or source file." : error.message;
  } finally {
    if (version === attachmentVersion) readingAttachment = false;
    controls();
  }
}

fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  fileInput.value = "";
  if (file && !promptBox.disabled) attachFile(file);
});

// Prevent the browser from inserting a Finder file URL into the user's prompt.
for (const type of ["dragover", "drop"]) {
  messageBar.addEventListener(type, event => {
    const data = event.dataTransfer;
    if (!data || !(data.types.includes("Files") || data.files.length ||
        data.types.includes("text/uri-list") && /^file:/im.test(data.getData("text/uri-list")))) return;
    event.preventDefault();
    if (promptBox.disabled) return;
    if (type === "dragover") data.dropEffect = "copy";
    else if (data.files.length === 1) attachFile(data.files[0]);
    else statusLine.textContent = data.files.length
      ? "Attach one file at a time." : "Drop the file from Finder or use Attach File.";
  });
}

function showProject(scope) {
  projectScope = scope ?? null;
  select("chat-project-context").hidden = !scope;
  select("chat-add-source").hidden = !scope;
  const supportsDraftsAndPhotos = ["campaign", "general"].includes(scope?.kind);
  select("chat-draft-mode").hidden = !supportsDraftsAndPhotos;
  select("chat-photo-tools").hidden = !supportsDraftsAndPhotos;
  if (supportsDraftsAndPhotos) select("chat-photo-tools").href = "/image#" + scope.id + "/photos";
  if (scope) {
    select("chat-project-name").textContent = scope.title;
    select("chat-project-library").href = "/projects#" + scope.id;
  }
}

function clearProjectSource() {
  projectSource = null;
  projectSourceCursor = null;
  select("chat-source-choice").hidden = true;
  select("chat-source-open").hidden = true;
}

async function loadProjectSources(before = null) {
  const scope = projectScope?.id;
  const current = conversation;
  if (!scope) return;
  const page = await api("project-entries", {project: scope, before});
  if (scope !== projectScope?.id || conversation !== current) return;
  const list = select("chat-source-select");
  if (!before) list.replaceChildren(new Option("Choose an entry", ""));
  for (const item of page.items) {
    const option = new Option(item.title + " · r" + item.revision, item.id);
    option.dataset.revision = item.revision;
    list.add(option);
  }
  projectSourceCursor = page.next;
  select("chat-source-choice").hidden = false;
  select("chat-source-older").hidden = !page.next;
  list.focus();
}
select("chat-add-source").addEventListener("click", () => {
  setTools(false);
  loadProjectSources().catch(report);
});
select("chat-source-older").addEventListener("click", () => loadProjectSources(projectSourceCursor).catch(report));
select("chat-source-select").addEventListener("change", (event) => {
  const choice = event.target.selectedOptions[0];
  projectSource = choice?.value ? {entry: choice.value, revision: Number(choice.dataset.revision)} : null;
  if (projectSource) {
    setAttachment(null);
    select("chat-source-open").href = "/projects#" + projectScope.id + "/source/" + projectSource.entry;
  }
  select("chat-source-open").hidden = !projectSource;
  pending = null;
  controls();
});
select("chat-source-remove").addEventListener("click", () => {
  clearProjectSource();
  pending = null;
  controls();
  promptBox.focus();
});

async function startDraft(mode, thinking) {
  const project = projectScope.id;
  const id = conversation;
  try {
    if (!draftPending) {
      const options = await api("project-generation-options", {project});
      const aliases = Object.keys(options.aliases).filter(alias => options.aliases[alias].includes(mode));
      const specialist = preferredThinking !== "low" && (!thinking || thinking === "medium") && aliases.includes("narrator");
      const studioThinking = !specialist && thinking && aliases.includes("coding");
      const model = specialist ? "narrator" : preferredThinking === "low"
        ? aliases.find(alias => alias === "general-chat") : studioThinking ? "coding" : aliases[0];
      if (thinking && thinking !== "medium" && !studioThinking && !specialist) throw new Error("thinking_unavailable");
      if (!model) throw new Error(preferredThinking === "low" ? "thinking_unavailable" : "mode_unqualified");
      draftPending = {
        thread: id, project, mode, alias: model, brief: promptBox.value, required: projectSource ? [projectSource] : [],
        incarnation: options.incarnation, key: key(), thinking: studioThinking ? thinking : undefined,
      };
    }
    await api("project-generate", draftPending);
    draftPending = null;
    draftMode = false;
    promptBox.value = "";
    clearProjectSource();
    await readThread(id);
  } catch (error) {
    if (["mode_unqualified", "thinking_unavailable", "conflict", "context_limit", "ledger_changed"].includes(error.message)) draftPending = null;
    statusLine.textContent = error.message === "mode_unqualified"
      ? clusterUnavailable
      : error.message === "thinking_unavailable" ? "That thinking level is unavailable for this campaign draft."
      : "The campaign draft could not start. Your prompt is still here.";
  }
}

function readDrafts(id, drafts) {
  clearTimeout(draftTimer);
  if (!drafts.length || !projectScope) return;
  const project = projectScope.id;
  const panel = select("chat-draft-results");
  async function update() {
    if (id !== conversation) return;
    let refresh = false;
    for (const {job, mode} of drafts.slice().reverse()) {
      const call = {project, job};
      const result = await api("project-generation-status", call);
      if (id !== conversation) return;
      let card = mediaCards.get(job);
      if (!card) {
        card = document.createElement("article");
        card.dataset.draftJob = job;
        mediaCards.set(job, card);
        (timelineSlots.get(job) ?? panel).append(card);
      }
      const state = result.review || result.state;
      refresh ||= busy.has(state);
      const viewState = state + ":" + Boolean(result.answer);
      if (card.dataset.state === viewState) continue;
      card.dataset.state = viewState;
      const title = document.createElement("strong");
      title.textContent = "GM private · " + mode + " draft";
      const status = document.createElement("p");
      status.textContent = result.reason === "waiting_capacity" ? "Queued"
        : ["failed", "interrupted", "expired"].includes(state) ? clusterUnavailable : state;
      card.replaceChildren(title, status);
      if (result.answer) {
        const answer = document.createElement("pre");
        answer.textContent = result.answer;
        card.append(answer);
        if (!result.review) {
          const link = document.createElement("a");
          link.textContent = "Review in Project";
          link.href = "/projects#" + project + "/draft/" + job;
          card.append(link);
        }
      }
      if (busy.has(state)) {
        const stop = document.createElement("button");
        stop.type = "button";
        stop.textContent = "Stop draft";
        stop.onclick = () => api("project-generation-stop", call).then(update).catch(report);
        card.append(stop);
      }
      panel.hidden = false;
    }
    if (refresh && id === conversation) draftTimer = setTimeout(() => update().catch(report), 1400);
  }
  update().catch(report);
}

select("chat-draft-dismiss").addEventListener("click", () => {
  draftMode = false;
  draftPending = null;
  controls();
  promptBox.focus();
});
select("chat-draft-mode").addEventListener("click", () => {
  draftMode = true;
  imageMode = false;
  researchMode.checked = false;
  setTools(false);
  controls();
  promptBox.focus();
});

const artResults = select("chat-art-results");

function clearImages() {
  clearTimeout(imagePoll);
  ++imageVersion;
  for (const url of imageURLs) URL.revokeObjectURL(url);
  imageURLs.clear();
  artResults.replaceChildren();
  artResults.hidden = true;
}

function reportImage(error) {
  if (!["art_unavailable", "route"].includes(error.message)) report(error);
}

async function readImages(id) {
  const followLatest = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 64;
  const version = ++imageVersion;
  let items;
  if (timeline) {
    items = [];
    for (const {id: request} of timeline.filter(item => item.kind === "image")) {
      if (id !== conversation || version !== imageVersion) return;
      try {
        const result = await api("project-chat-art-status", {project: id, request});
        items.push({request, state: result.state});
      } catch {
        items.push({request, state: "unavailable"});
      }
    }
  } else {
    const page = await api("project-chat-art-history", {project: id});
    items = page.items.slice(0, 12).reverse();
  }
  if (id !== conversation || version !== imageVersion) return;
  for (const {request, state} of items) {
    const scope = {project: id, request};
    let card = mediaCards.get(request);
    if (!card) {
      card = document.createElement("article");
      card.dataset.imageRequest = request;
      mediaCards.set(request, card);
      (timelineSlots.get(request) ?? artResults).append(card);
    }
    if (card.dataset.state === state) continue;
    const previous = card.querySelector("img")?.src;
    if (previous && imageURLs.delete(previous)) URL.revokeObjectURL(previous);
    card.replaceChildren();
    const label = document.createElement("p");
    label.textContent = ({queued: "Queued", failed: clusterUnavailable, unavailable: clusterUnavailable, running: "Creating your image",
      checking: "Reviewing the image", ready: "Loading checked image",
      withheld: "Generation of illicit content is not permitted on this platform."})[state] ?? "Artwork " + state;
    card.append(label);
    artResults.hidden = false;
    if (["queued", "running", "checking"].includes(state)) {
      const stop = document.createElement("button");
      stop.type = "button";
      stop.textContent = "Stop image";
      stop.addEventListener("click", async () => {
        try { await api("project-chat-art-stop", scope); await readImages(id); }
        catch (error) { reportImage(error); }
      });
      card.append(stop);
    } else if (state === "ready") {
      try {
        const response = await checkedImage(scope);
        if (id !== conversation || version !== imageVersion) return;
        const url = URL.createObjectURL(response);
        imageURLs.add(url);
        const picture = document.createElement("img");
        picture.src = url;
        picture.alt = "Checked private artwork";
        picture.addEventListener("load", () => {
          label.textContent = `${picture.naturalWidth} × ${picture.naturalHeight}`;
        }, {once: true});
        const download = document.createElement("button");
        download.type = "button";
        download.textContent = "Download PNG";
        download.addEventListener("click", async () => {
          try {
            const png = await checkedImage(scope);
            if (id !== conversation) return;
            const link = document.createElement("a");
            link.href = URL.createObjectURL(png);
            link.download = "fios-artwork.png";
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 1000);
          } catch { label.textContent = "This image is no longer available."; }
        });
        card.append(picture, download);
      } catch {
        label.textContent = "This image is currently unavailable.";
        continue;
      }
    }
    card.dataset.state = state;
  }
  if (id === conversation && version === imageVersion) {
    if (followLatest) transcript.scrollTop = transcript.scrollHeight;
    clearTimeout(imagePoll);
    if (items.length) imagePoll = setTimeout(() => readImages(id).catch(error => {
      if (conversation === id) {
        clearImages();
        reportImage(error);
      }
    }), 2000);
  }
}

async function checkedImage(scope) {
  const response = await fetch("/api/v1/chat/project-chat-art-image", {
    method: "POST", headers: {"Content-Type": "application/json", "X-Chat-CSRF": csrf},
    body: JSON.stringify(scope),
  });
  if (!response.ok || response.headers.get("Content-Type") !== "image/png") throw new Error("art_unavailable");
  return response.blob();
}

async function createImage() {
  if (!conversation) {
    artCreateKey ??= key();
    const created = await api("create", {key: artCreateKey});
    artCreateKey = null;
    conversation = created.id;
    history.replaceState(null, "", "#" + conversation);
  }
  const project = conversation;
  const edition = "campaign";
  try {
    const options = await api("project-chat-art-options", {project, edition});
    if (!options.generation) throw new Error("art_unavailable");
    if (!artPending) {
      artPending = {
        project, edition, style: "fantasy", subjects: [], brief: promptBox.value,
        ratio: select("chat-art-ratio").value, resolution: select("chat-art-resolution").value.toLowerCase(),
        incarnation: options.generation, key: key(), seed: crypto.getRandomValues(new Uint32Array(1))[0],
      };
    }
    await api("project-chat-art-submit", artPending);
    artPending = null;
    imageMode = false;
    promptBox.value = "";
    statusLine.textContent = "";
    await readThread(project);
    if (!timeline) await readImages(project);
    await loadHistory();
  } catch (error) {
    if (error.message === "ledger_changed") artPending = null;
    report(error);
  }
}

function setImageMode(enabled) {
  imageMode = enabled;
  textModeDraft = enabled ? null : promptBox.value;
  artPending = null;
  draftMode = false;
  researchMode.checked = false;
  setTools(false);
  controls();
  promptBox.focus();
}
select("chat-create-image").addEventListener("click", () => setImageMode(!wantsImage(promptBox.value)));
select("chat-text-mode").addEventListener("click", () => setImageMode(false));
const recovered = JSON.parse(sessionStorage.getItem("fios-search-receipt") || "null");
if (recovered) {
  searchReceipt = recovered;
  conversation = recovered.id;
}
const recoveredResearch = savedResearch();
if (recoveredResearch) {
  researchReceipt = recoveredResearch;
  researchMode.checked = true;
  conversation = recoveredResearch.id;
  readThread().catch(report);
}

async function refresh() {
  try {
    if (searchReceipt && !submitting) {
      const status = await api(cancellingSearch ? "search-cancel" : "search-status", searchReceipt);
      await showSearch(status);
    }
    if (researchReceipt && !submitting && !stoppingResearch) await updateResearch();
    await loadCatalog();
    if (!searchReceipt && !researchReceipt && !submitting && !streams.has(conversation) && busy.has(currentTurn?.state)) await readThread();
  } catch (error) { report(error); }
  setTimeout(refresh, 1000);
}

if (!conversation && linkedConversation()) navigate(linkedConversation(), false);
if (!conversation && location.hash === "#create-image") {
  imageMode = true;
  controls();
}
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
