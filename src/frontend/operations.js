"use strict";

const operationsPanel = document.querySelector("#operations");
const feedback = document.querySelector("#operations-feedback");
const metricList = document.querySelector("#operations-metrics");
const hosts = [...operationsPanel.querySelectorAll("[data-host]")];
const releasePanel = operationsPanel.querySelector("#operations-releases");
const releaseSelect = operationsPanel.querySelector("#release-selection");
const studioPanel = operationsPanel.querySelector("#studio-releases");
const studioSelect = operationsPanel.querySelector("#studio-release-host");
const studioRelease = operationsPanel.querySelector("#studio-release-revision");
const studioPrevious = operationsPanel.querySelector("#studio-release-previous");
const prefix = "/api/v1/operations/";
let csrf;
let latest;
let busy = false;
const lastOperation = "fios.operations.last";
let pending = sessionStorage.getItem(lastOperation);
let retry;
let releases;

async function read(path, options) {
  const response = await fetch(prefix + path, options);
  const payload = await response.json();
  if (!response.ok) {
    const error = new Error(payload.reason || "Operations unavailable");
    error.status = response.status;
    throw error;
  }
  return payload;
}

function term(name, value) {
  const label = document.createElement("dt");
  label.textContent = name;
  const cell = document.createElement("dd");
  cell.textContent = value;
  metricList.append(label, cell);
}

function dependencyActions(group, services) {
  const actions = group.querySelector("[data-dependency-actions]");
  if (actions.dataset.services === services.join(",")) return;
  actions.dataset.services = services.join(",");
  actions.replaceChildren(...services.map(service => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.action = "retry-dependency";
    button.dataset.service = service;
    button.textContent = `Retry ${service} recovery`;
    return button;
  }));
}

function draw(data) {
  latest = data;
  for (const group of hosts) {
    const node = data.hosts[group.dataset.host];
    const state = node.draining ? "Draining" : "Accepting work";
    const capacity = node.fresh ? `${(node.available_bytes / 1073741824).toFixed(1)} GiB available`
      : node.last_report_at === null ? "Capacity unknown" : "Capacity stale";
    const observed = node.last_report_at === null ? "No report" : new Date(node.last_report_at * 1000).toLocaleTimeString();
    const hold = node.reservation ? ` · Reservation ${node.reservation}` : "";
    const model = node.resident_revision ? ` · Model ${node.resident_revision.slice(0, 12)}` : "";
    const pressure = node.pressure ? ` · Memory pressure ${node.pressure}` : "";
    const dependencies = node.dependencies ? Object.entries(node.dependencies).map(
      ([name, status]) => `${name}: ${status.replaceAll("_", " ")}`).join(", ") : "Dependencies unknown";
    const dispatch = node.dispatch_ready ? "Ready to dispatch" : "Dispatch unavailable";
    group.querySelector("[data-status]").textContent =
      `${state} · ${capacity} · ${observed}${pressure}${model}${hold} · ${dispatch} · ${dependencies}`;
    group.disabled = busy;
    group.querySelector('[data-action="drain"]').disabled = node.draining;
    group.querySelector('[data-action="unload"]').disabled = !node.resume_ready || !node.resident_revision;
    group.querySelector('[data-action="resume"]').disabled = !node.resume_ready;
    dependencyActions(group, node.retryable);
  }
  for (const [panel, host] of [[releasePanel, "fios-core"], [studioPanel, studioSelect.value]]) {
    panel.disabled = busy;
    const node = data.hosts[host];
    for (const verb of ["apply", "rollback"]) {
      panel.querySelector(`[data-action="${verb}"]`).disabled = !node?.draining || !!node.reservation;
    }
  }
  const usage = data.usage;
  metricList.replaceChildren();
  term("Queued jobs", data.queued);
  if (data.search) {
    term("Web search requests", data.search.dispatch_count);
    term("Profiles with web search", data.search.enabled_profiles);
  }
  if (data.research) {
    term("Deep Research", data.research.enabled ? "Enabled" : "Unavailable");
    term("Research runs", `${data.research.active} active · ${data.research.published} published`);
    term("Research reader requests", data.research.page_dispatches);
  }
  term("Failed or expired jobs", data.recent_errors);
  for (const direction of ["input", "output"]) {
    const totals = usage.tokens[direction];
    term(`${direction === "input" ? "Input" : "Output"} tokens`,
      `${totals.measured} measured · ${totals.estimated} estimated · ${totals.unknown_attempts} attempts unknown`);
  }
  for (const [key, label, units] of [
    ["first_generated_ms", "Median prefill to first generated token", "ms"],
    ["decode_tokens_per_second", "Median decode rate", "tokens/s"],
  ]) {
    const metric = usage.timings[key];
    const value = metric.median === null ? "Unknown" : `${metric.median} ${units} · ${metric.samples} measurements`;
    term(label, `${value} · ${metric.unknown} attempts without a measurement`);
  }
  const totals = usage.costs.map(cost => `${cost.amount} ${cost.currency} · ${cost.version} per-token tariff`);
  if (usage.unpriced_attempts) totals.push(`${usage.unpriced_attempts} attempts with unpriced tokens`);
  term("Measured cost", totals.length ? totals.join(" · ") : "No priced usage");
}

async function refresh() {
  try {
    if (!csrf) csrf = (await read("session")).csrf;
    if (!releases) {
      const catalog = await read("releases");
      releases = catalog.releases;
      for (const item of releases) {
        const label = `${item.component} · ${item.artifact.slice(0, 12)} · from ${item.predecessor.slice(0, 12)}`;
        const option = new Option(label, item.artifact);
        releaseSelect.add(option);
      }
      releasePanel.hidden = !releases.length;
      for (const host of catalog.studio_hosts) studioSelect.add(new Option(host));
      studioPanel.hidden = !catalog.studio_hosts.length;
    }
    draw(await read("status"));
    if (pending) {
      try {
        const result = await read(pending);
        const recovery = result.reason === "rollback_failed"
          ? " Keep the affected hosts drained and inspect the host watchdog before recovery."
          : result.reason === "release_reverted"
            ? " Check dependency readiness before resuming the host."
            : "";
        feedback.textContent = `${result.host} · ${result.reason.replaceAll("_", " ")} · Operation ${result.id}.${recovery}`;
        if (["succeeded", "failed", "failed-held", "reverted", "expired"].includes(result.state)) pending = undefined;
      } catch (error) {
        if (error.status !== 404) throw error;
        sessionStorage.removeItem(lastOperation);
        pending = undefined;
      }
    }
  } catch (error) {
    feedback.textContent = error.message.replaceAll("_", " ");
    for (const group of hosts) group.disabled = true;
    releasePanel.disabled = true;
    studioPanel.disabled = true;
  }
}

operationsPanel.addEventListener("click", async event => {
  const verb = event.target.dataset.action;
  if (!verb || !latest || busy) return;
  const hostGroup = event.target.closest("fieldset");
  const studio = hostGroup === studioPanel;
  if (studio && !(studioRelease.reportValidity() && studioPrevious.reportValidity())) return;
  const host = studio ? studioSelect.value : hostGroup.dataset.host || hostGroup.dataset.releaseHost;
  const service = event.target.dataset.service;
  const node = latest.hosts[host];
  const release = studio ? {revision: studioRelease.value, previous: studioPrevious.value}
    : hostGroup === releasePanel ? releases[releaseSelect.selectedIndex] : null;
  const previous = retry && retry.host === host && retry.verb === verb && retry.service === service
    && (!release || (retry.revision === release.revision && retry.previous === release.previous)) ? retry : null;
  retry = previous || {verb, host, generation: node.generation, incarnation: latest.incarnation, key: crypto.randomUUID()};
  if (!previous && verb === "unload") retry.revision = node.resident_revision;
  if (!previous && verb === "retry-dependency") retry.service = service;
  if (!previous && release) {
    retry.revision = release.revision;
    retry.previous = release.previous;
  }
  busy = true;
  draw(latest);
  try {
    const result = await read("submit", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Chat-CSRF": csrf},
      body: JSON.stringify(retry),
    });
    retry = undefined;
    pending = result.id;
    sessionStorage.setItem(lastOperation, result.id);
  } catch (error) {
    if (["stale_generation", "stale_incarnation", "readiness_required", "waiting_for_cleanup", "resident_changed"]
      .includes(error.message)) retry = undefined;
    feedback.textContent = error.message.replaceAll("_", " ");
  } finally {
    busy = false;
    await refresh();
  }
});

studioSelect.addEventListener("change", () => { if (latest) draw(latest); });
refresh();
setInterval(() => { if (!busy) refresh(); }, 5000);
