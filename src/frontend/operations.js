"use strict";

const operationsPanel = document.querySelector("#operations");
const feedback = document.querySelector("#operations-feedback");
const metricList = document.querySelector("#operations-metrics");
const hosts = [...document.querySelectorAll("#operations [data-host]")];
const releasePanel = document.querySelector("#operations-releases");
const releaseSelect = document.querySelector("#release-selection");
const studioPanel = document.querySelector("#studio-releases");
const studioSelect = document.querySelector("#studio-release-host");
const studioRelease = document.querySelector("#studio-release-revision");
const studioPrevious = document.querySelector("#studio-release-previous");
const prefix = "/api/v1/operations/";
let csrf;
let latest;
let busy = false;
const lastOperation = "fios.operations.last";
let pending = sessionStorage.getItem(lastOperation);
let retry;
let releases;
let lastSnapshot = null;
let refreshing = false;
const gib = 1073741824;
const refreshInterval = 30000;

function hostname(slot) {
  return document.getElementById("host-" + slot)?.dataset.hostname ?? slot;
}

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
  const item = document.createElement("div");
  item.append(label, cell);
  metricList.append(item);
}

function fieldList(fields) {
  return fields.map(([label, value, fullValue]) => {
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    const row = document.createElement("div");
    term.textContent = label;
    if (fullValue) {
      const revision = document.createElement("code");
      revision.className = "host-revision";
      revision.textContent = value;
      revision.title = fullValue;
      revision.setAttribute("aria-label", fullValue);
      description.append(revision);
    } else {
      description.textContent = value;
    }
    row.append(term, description);
    return row;
  });
}

function updateGauge(gauge, value, maximum, text, caption) {
  const measured = Number.isFinite(value) && Number.isFinite(maximum) && maximum > 0 && value >= 0;
  const fill = gauge.querySelector("[data-gauge-fill]");
  const meter = gauge.querySelector("meter");
  gauge.querySelector("[data-gauge-value]").textContent = measured ? text : "—";
  gauge.querySelector("[data-gauge-caption]").textContent = caption;
  fill.toggleAttribute("hidden", !measured);
  meter.hidden = !measured;
  if (measured) {
    fill.setAttribute("stroke-dasharray", Math.min(100, 100 * value / maximum) + " 100");
    meter.max = maximum;
    meter.value = Math.min(value, maximum);
    meter.setAttribute("aria-valuetext", text + " · " + caption);
  }
}

function drawPair(pair) {
  const state = document.getElementById("pair-state");
  if (!state) return;
  const capitalize = value => value.charAt(0).toUpperCase() + value.slice(1);
  state.textContent = pair ? capitalize(pair.state.replaceAll("_", " ")) : "Unavailable";
  document.getElementById("pair-reason").textContent = pair ? ({
    unqualified: "No qualified paired profile", waiting_capacity: "Waiting for capacity",
    ready: "Ready to accept paired work",
  })[pair.reason] ?? pair.reason.replaceAll("_", " ") : "No paired status received";
  document.getElementById("pair-ranks").replaceChildren(...(pair?.ranks ?? []).map(rank => {
    const row = document.createElement("tr");
    const name = document.createElement("th");
    name.scope = "row";
    name.textContent = hostname(rank.slot);
    row.append(name);
    for (const text of [capitalize(rank.phase), rank.fresh ? "Current" : "Unavailable", rank.transport ?? "—"]) {
      const cell = row.insertCell();
      cell.textContent = text;
    }
    return row;
  }));
}

async function refreshInventory() {
  try {
    const response = await fetch("/api/v1/cluster");
    if (!response.ok) throw new Error("Inventory unavailable");
    const data = await response.json();
    window.fiosInsights?.inventory(data.nodes);
    const reporting = data.nodes.filter(node => node.state === "reporting").length;
    document.querySelector("#cluster-reporting").textContent = reporting + " of " + data.nodes.length + " hosts reporting";
    document.querySelector("#cluster-checked").textContent = new Date(data.observed_at * 1000).toLocaleTimeString();
    drawPair(data.paired);
    for (const node of data.nodes) {
      const card = document.getElementById("host-" + node.id);
      if (!card) continue;
      const inventory = card.querySelector("[data-inventory-state]");
      inventory.className = "state " + node.state;
      inventory.textContent = ({
        not_enrolled: "Not enrolled", revoked: "Revoked", unknown: "Telemetry unavailable",
      })[node.enrollment] ?? ({
        reporting: "Reporting", stale: "Stale sample", awaiting: "Awaiting sample", invalid: "Invalid sample",
      })[node.state];
      const sample = node.observation;
      const cpu = card.querySelector('[data-gauge="cpu"]');
      const ram = card.querySelector('[data-gauge="ram"]');
      if (sample && node.state === "reporting") {
        const actual = Number.isFinite(sample.cpu_busy_pct);
        const label = actual ? "CPU busy" : "CPU load";
        cpu.querySelector("h4").textContent = label;
        cpu.querySelector("meter").setAttribute("aria-label", label);
        updateGauge(cpu, actual ? sample.cpu_busy_pct : sample.load_1m, actual ? 100 : sample.logical_cpus,
          actual ? sample.cpu_busy_pct.toFixed(1) + "%" : sample.load_1m.toFixed(2),
          actual ? "1 min load · " + sample.load_1m.toFixed(2) : "1 min · " + sample.logical_cpus + " logical CPUs");
        const used = sample.memory_used_bytes;
        if (Number.isFinite(used)) {
          updateGauge(ram, used / gib, sample.memory_bytes / gib, (used / gib).toFixed(1) + " GiB",
            "Installed RAM · " + (sample.memory_bytes / gib).toFixed(1) + " GiB");
        } else {
          updateGauge(ram, null, null, "", "Memory usage sample unavailable");
        }
      } else {
        const reason = sample ? "Inventory sample stale" : "Awaiting inventory";
        updateGauge(cpu, null, null, "", reason);
        updateGauge(ram, null, null, "", reason);
      }
      const detail = card.querySelector("[data-native-details]");
      if (sample) {
        const fields = document.createElement("dl");
        const hardware = [
          ["System Data Volume Free", sample.disk_free_bytes === undefined ? "Unavailable"
            : (sample.disk_free_bytes / gib).toFixed(1) + " of " + (sample.disk_total_bytes / gib).toFixed(1) + " GiB"],
          ["Swap Used", sample.swap_used_bytes === undefined ? "Unavailable"
            : (sample.swap_used_bytes / gib).toFixed(2) + " GiB"],
        ];
        if (node.id !== "fios-core") {
          hardware.push(["Direct Link Receive / Transmit", sample.link_rx_bytes_s === undefined ? "Unavailable"
            : (sample.link_rx_bytes_s / 1048576).toFixed(2) + " / " + (sample.link_tx_bytes_s / 1048576).toFixed(2) + " MiB/s"],
          ["Direct Link Errors Since Boot", String(sample.link_errors ?? "Unavailable")]);
        }
        fields.replaceChildren(...fieldList([
          ["Physical Memory", (sample.memory_bytes / gib).toFixed(1) + " GiB"],
          ["Logical CPUs", String(sample.logical_cpus)],
          ["Load Average (1 min)", sample.load_1m.toFixed(2)],
          ...hardware,
          ["Observed", new Date(sample.sampled_at * 1000).toISOString().replace("T", " ").replace(".000Z", " UTC")],
        ]));
        detail.replaceChildren(fields);
      } else {
        detail.textContent = "No Usable Host Observation";
      }
    }
  } catch {
    window.fiosInsights?.inventory([]);
    drawPair(null);
    document.querySelector("#cluster-reporting").textContent = "Inventory unavailable";
    for (const card of document.querySelectorAll("[data-inventory-host]")) {
      const inventory = card.querySelector("[data-inventory-state]");
      inventory.className = "state invalid";
      inventory.textContent = "Telemetry unavailable";
      updateGauge(card.querySelector('[data-gauge="cpu"]'), null, null, "", "Inventory unavailable");
      updateGauge(card.querySelector('[data-gauge="ram"]'), null, null, "", "Inventory unavailable");
    }
  }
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

function drawOverview(data) {
  const nodes = Object.entries(data.hosts);
  const summary = document.querySelector("#cluster-summary");
  const attention = document.querySelector("#cluster-attention");
  if (!summary || !attention) return;
  const metrics = {
    ready: nodes.filter(([, node]) => node.dispatch_ready).length + " / " + nodes.length,
    queued: data.queued,
    reserved: nodes.filter(([, node]) => node.reservation).length,
    errors: data.recent_errors,
  };
  for (const item of summary.querySelectorAll("[data-summary]")) {
    item.textContent = metrics[item.dataset.summary];
  }
  summary.hidden = false;
  const unavailable = nodes.filter(([, node]) => !node.dispatch_ready && !node.reservation && !node.draining);
  for (const [host, node] of nodes) {
    const card = document.querySelector(`[data-inventory-host="${host}"]`);
    if (!card) continue;
    const dispatch = node.draining ? "Draining" : node.reservation ? "Reserved"
      : node.dispatch_ready ? "Ready for dispatch" : "Dispatch unavailable";
    const state = card.querySelector("[data-dispatch]");
    state.textContent = dispatch;
    state.hidden = false;
    const pressure = card.querySelector("[data-pressure]");
    pressure.textContent = node.pressure ? "Memory pressure " + node.pressure : "";
    pressure.hidden = !node.pressure;
    const observed = node.last_report_at === null ? "Unknown"
      : `${Math.round(Math.max(0, data.observed_at - node.last_report_at))}s Ago`;
    const details = card.querySelector("[data-worker-details]");
    const titleCase = value => value.replaceAll(/[-_ ]+/g, " ").replaceAll(/\b[a-z]/g, initial => initial.toUpperCase());
    const fields = [
      ["Worker Capacity Sample", observed],
      ["Memory Pressure", titleCase(node.pressure ?? "unknown")],
      ["Resident Revision", node.resident_revision ? node.resident_revision.slice(0, 12) + "…" : "Unknown",
        node.resident_revision],
      ["Reservation", node.reservation ?? "None"],
      ...Object.entries(node.dependencies ?? {}).map(([label, value]) =>
        [label === "orbstack" ? "OrbStack" : titleCase(label), titleCase(value)]),
    ];
    if (!node.dependencies) fields.push(["Dependencies", "Unknown"]);
    details.replaceChildren(...fieldList(fields));
    details.hidden = false;
  }
  const signature = JSON.stringify(unavailable.map(([host, node]) => [host, node.last_report_at === null, node.fresh]));
  if (attention.dataset.signature === signature) return;
  attention.dataset.signature = signature;
  attention.replaceChildren();
  for (const [host, node] of unavailable) {
    const link = document.createElement("a");
    link.href = "#host-" + host;
    link.textContent = hostname(host) + " dispatch unavailable";
    const line = document.createElement("div");
    line.append(link, document.createTextNode(node.last_report_at === null ? " · Awaiting capacity report"
      : node.fresh ? " · Check dependencies" : " · Worker capacity sample is stale"));
    attention.append(line);
  }
  attention.hidden = unavailable.length === 0;
}

function draw(data) {
  latest = data;
  lastSnapshot = data.observed_at;
  document.querySelector("#operation-snapshot").textContent =
    "Worker snapshot " + new Date(data.observed_at * 1000).toLocaleTimeString();
  drawOverview(data);
  for (const group of hosts) {
    const node = data.hosts[group.dataset.host];
    const state = node.draining ? "Draining" : "Accepting work";
    const capacity = node.fresh ? `${(node.available_bytes / 1073741824).toFixed(1)} GiB available`
      : node.last_report_at === null ? "Capacity unknown" : "Capacity stale";
    const observed = node.last_report_at === null ? "No report" : new Date(node.last_report_at * 1000).toLocaleTimeString();
    const hold = node.reservation ? ` · Reservation ${node.reservation}` : "";
    const model = node.resident_revision ? ` · Model ${node.resident_revision.slice(0, 12)}` : "";
    const dispatch = node.dispatch_ready ? "Ready to dispatch" : "Dispatch unavailable";
    group.querySelector("[data-status]").textContent =
      `${state} · ${capacity} · ${observed} · ${dispatch}${model}${hold}`;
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
  if (data.search) {
    term("Web search requests to date", data.search.dispatch_count);
    term("Profiles with web search", data.search.enabled_profiles);
  }
  if (data.research) {
    term("Deep Research", data.research.enabled ? "Enabled" : "Unavailable");
    term("Research runs", `${data.research.active} active · ${data.research.published} published`);
    term("Research reader requests", data.research.page_dispatches);
  }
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
  if (refreshing) return;
  refreshing = true;
  const inventory = refreshInventory();
  if (!operationsPanel) {
    await window.fiosInsights?.refreshWorkloads();
    refreshing = false;
    return inventory;
  }
  try {
    if (!csrf) csrf = (await read("session")).csrf;
    if (!releases) {
      const catalog = await read("releases");
      releases = catalog.releases;
      for (const item of releases) {
        const label = `${item.component} · ${item.artifact.slice(0, 12)} · from ${item.predecessor.slice(0, 12)}`;
        const option = new Option(label, item.artifact);
        option.dataset.component = item.component;
        releaseSelect.add(option);
      }
      releasePanel.hidden = !releases.length;
      for (const host of catalog.studio_hosts) studioSelect.add(new Option(hostname(host), host));
      studioPanel.hidden = !catalog.studio_hosts.length;
    }
    const status = await read("status");
    await inventory;
    draw(status);
    if (pending) {
      try {
        const result = await read(pending);
        const recovery = result.reason === "rollback_failed"
          ? " Keep the affected hosts drained and inspect the host watchdog before recovery."
          : result.reason === "release_reverted"
            ? " Check dependency readiness before resuming the host."
            : "";
        feedback.textContent = `${hostname(result.host)} · ${result.reason.replaceAll("_", " ")} · Operation ${result.id}.${recovery}`;
        if (["succeeded", "failed", "failed-held", "reverted", "expired"].includes(result.state)) pending = undefined;
      } catch (error) {
        if (error.status !== 404) throw error;
        sessionStorage.removeItem(lastOperation);
        pending = undefined;
      }
    }
    await window.fiosInsights?.refresh(read, status);
  } catch (error) {
    await inventory;
    feedback.textContent = "Operations status unavailable. " + error.message.replaceAll("_", " ");
    latest = undefined;
    const snapshot = document.querySelector("#operation-snapshot");
    snapshot.textContent = lastSnapshot === null ? "Waiting for a worker snapshot."
      : "Last successful worker snapshot " + new Date(lastSnapshot * 1000).toLocaleTimeString();
    document.querySelector("#cluster-summary").hidden = true;
    document.querySelector("#cluster-attention").hidden = true;
    delete document.querySelector("#cluster-attention").dataset.signature;
    for (const card of document.querySelectorAll("[data-inventory-host]")) {
      const dispatch = card.querySelector("[data-dispatch]");
      dispatch.textContent = "Worker status unavailable";
      dispatch.hidden = false;
      card.querySelector("[data-pressure]").hidden = true;
    }
    for (const group of hosts) group.disabled = true;
    releasePanel.disabled = true;
    studioPanel.disabled = true;
  } finally {
    refreshing = false;
  }
}

operationsPanel?.addEventListener("click", async event => {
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
  const changedRelease = release ? " · Release " + retry.revision.slice(0, 12) : "";
  if (!previous && !window.confirm(`Confirm ${verb} on ${hostname(host)}${service ? " · " + service : ""}${changedRelease}?`)) {
    retry = undefined;
    return;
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

studioSelect?.addEventListener("change", () => { if (latest) draw(latest); });
refresh();
setInterval(() => { if (!busy) refresh(); }, refreshInterval);
