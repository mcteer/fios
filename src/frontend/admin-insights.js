"use strict";

window.fiosInsights = (() => {
  const byId = id => document.getElementById(id);
  const number = new Intl.NumberFormat();
  const timestamp = seconds => new Date(seconds * 1000).toLocaleString();
  const labels = {"fios-core": "core", "studio-a": "edge-a", "studio-b": "edge-b", cluster: "Cluster"};
  const section = byId("cluster-workloads");
  const usage = byId("usage-report");
  const historyStatus = byId("host-history-status");
  const maintenance = byId("maintenance-history");
  const svgNamespace = "http://www.w3.org/2000/svg";
  let request, snapshot, maintenanceData, historyData, usageData;
  let observedHosts = [];
  let usageRequest = 0;
  let historyRequest = 0;

  function element(tag, value) {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    return node;
  }

  function svg(tag, attributes) {
    const node = document.createElementNS(svgNamespace, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    return node;
  }

  function term(label, value, detail) {
    const group = element("div");
    group.append(element("dt", label), element("dd", value));
    if (detail) group.append(element("dd", detail));
    return group;
  }

  const chartSelection = new WeakMap();
  const chartNumber = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
  const shortTime = new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit"});
  const shortDate = new Intl.DateTimeFormat(undefined, {month: "short", day: "numeric"});
  const dateAndTime = new Intl.DateTimeFormat(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  const formatAt = (formatter, at) => formatter.format(at * 1000);
  const valueLabel = (value, unit) => Number.isFinite(value) ? chartNumber.format(value) + unit : "—";

  function chartTable(name, rows, series, value, open) {
    const details = element("details");
    details.open = open;
    details.append(element("summary", "View chart data"));
    const wrapper = element("div");
    wrapper.className = "admin-table-wrap";
    const table = element("table");
    table.setAttribute("aria-label", name);
    const heading = table.createTHead().insertRow();
    for (const label of ["Time", ...series.map(line => line.label)]) {
      const header = element("th", label);
      header.scope = "col";
      heading.append(header);
    }
    const body = table.createTBody();
    for (const row of rows) {
      const record = body.insertRow();
      record.insertCell().textContent = timestamp(row.at);
      for (const point of row.values) record.insertCell().textContent = value(point);
    }
    wrapper.append(table);
    details.append(wrapper);
    return details;
  }

  function chartTicks(peak, integers, unit) {
    if (unit === "%" && peak > 75) return [0, 25, 50, 75, 100];
    const target = Math.max(1, peak) / 4;
    const magnitude = 10 ** Math.floor(Math.log10(target));
    const step = [1, 2, 2.5, 5, 10].map(factor => factor * magnitude).find(interval => interval >= target);
    const interval = integers ? Math.ceil(step) : step;
    const count = Math.max(1, Math.ceil(peak / interval));
    return Array.from({length: count + 1}, (_, index) => index * interval);
  }

  function chart(container, {name, start, end, step, unit = "", series, rows, annotations = [], bars = false,
                              integer = false, key = name}) {
    const peak = Math.max(0, ...rows.flatMap(row => bars
      ? [row.values[0]] : row.values.filter(Number.isFinite)));
    const hasSamples = rows.some(row => row.values.some(Number.isFinite));
    if (!hasSamples || (bars && peak === 0)) {
      const empty = element("p", bars ? "No recorded requests in this time range." : "No samples in this time range.");
      empty.className = "chart-empty";
      container.replaceChildren(empty);
      return;
    }
    const width = 720, height = 200;
    const ticks = chartTicks(peak, bars || integer, unit);
    const max = ticks.at(-1);
    const value = point => valueLabel(point, unit);
    const x = at => (at - start) / (end - start) * width;
    const y = point => height - 2 - point / max * (height - 4);
    const center = row => x(Math.min(end, row.at + step / 2));
    const graph = svg("svg", {viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none",
                             role: "img", "aria-label": name});
    const frame = element("div");
    frame.className = "chart-frame";
    const scale = element("div");
    scale.className = "chart-y-axis";
    scale.setAttribute("aria-hidden", "true");
    for (const tick of ticks) {
      const label = element("span", value(tick));
      label.style.top = y(tick) / height * 100 + "%";
      scale.append(label);
      graph.append(svg("line", {x1: 0, x2: width, y1: y(tick), y2: y(tick), class: "chart-grid"}));
    }
    const time = element("div");
    time.className = "chart-time-axis";
    time.setAttribute("aria-hidden", "true");
    const axisFormat = step >= 86400 ? shortDate : end - start >= 86400 ? dateAndTime : shortTime;
    for (let tick = 0; tick <= 4; tick++) {
      time.append(element("span", formatAt(axisFormat, start + (end - start) * tick / 4)));
    }
    const events = new Map();
    for (const event of annotations) {
      if (event.at < start || event.at > end) continue;
      const index = Math.min(rows.length - 1, Math.floor((event.at - start) / step));
      if (!events.has(index)) events.set(index, []);
      events.get(index).push(event);
    }
    for (const [index, changes] of events) {
      const marker = svg("circle", {cx: Math.max(5, Math.min(width - 5, center(rows[index]))),
                                   cy: 9, r: 3, class: "chart-event"});
      const title = svg("title", {});
      title.textContent = changes.map(event => labels[event.host] + " · " + display(event.reason)).join("\n");
      marker.append(title);
      graph.append(marker);
    }
    const stripe = svg("rect", {y: 0, height, class: "chart-highlight"});
    const rule = svg("line", {y1: 0, y2: height, class: "chart-crosshair"});
    graph.append(stripe);
    if (bars) {
      const barWidth = Math.min(40, x(start + step) * .67);
      for (const row of rows) {
        let base = 0;
        for (const [index, point] of row.values.slice(1).entries()) {
          if (!point) continue;
          graph.append(svg("rect", {
            x: center(row) - barWidth / 2, y: y(base + point), width: barWidth, height: y(base) - y(base + point),
            class: "chart-bar " + series[index + 1].style,
          }));
          base += point;
        }
      }
    } else {
      for (const [index, line] of series.entries()) {
        let path = "", connected = false;
        for (const [position, row] of rows.entries()) {
          const point = row.values[index];
          if (!Number.isFinite(point)) {
            connected = false;
            continue;
          }
          path += (connected ? " L" : " M") + center(row) + " " + y(point);
          if (!connected && !Number.isFinite(rows[position + 1]?.values[index])) {
            graph.append(svg("circle", {cx: center(row), cy: y(point), r: 3, class: "chart-dot " + line.style}));
          }
          connected = true;
        }
        graph.append(svg("path", {d: path, class: "chart-line " + line.style}));
      }
    }
    graph.append(rule);
    const dots = bars ? [] : series.map(line => {
      const dot = svg("circle", {r: 4, class: "chart-dot " + line.style});
      graph.append(dot);
      return dot;
    });

    const plot = element("div");
    plot.className = "chart-plot";
    const scrubber = element("div");
    scrubber.className = "chart-scrubber";
    scrubber.tabIndex = 0;
    scrubber.setAttribute("role", "slider");
    scrubber.setAttribute("aria-label", name + " time");
    scrubber.setAttribute("aria-valuemin", "1");
    scrubber.setAttribute("aria-valuemax", rows.length);
    plot.append(graph, scrubber);
    frame.append(scale, plot, time);

    const readout = element("div");
    readout.className = "chart-readout";
    const when = element("time");
    const eventText = element("p");
    eventText.className = "chart-event-text";
    const values = element("dl");
    values.className = "chart-readings";
    values.style.setProperty("--chart-columns", series.length);
    const readings = series.map(line => {
      const item = term(line.label, "—");
      item.className = line.style;
      values.append(item);
      return item.lastElementChild;
    });
    readout.append(when, values);
    const previous = chartSelection.get(container);
    const remembered = previous?.key === key && previous.at >= start && previous.at <= end;
    let selected = -1;

    function pick(index, user = false) {
      index = Math.max(0, Math.min(rows.length - 1, index));
      const row = rows[index];
      if (user) chartSelection.set(container, {key, at: row.at + step / 2});
      if (index === selected) return;
      selected = index;
      const marker = center(row);
      stripe.setAttribute("x", x(row.at));
      stripe.setAttribute("width", x(Math.min(end, row.at + step)) - x(row.at));
      rule.setAttribute("x1", marker);
      rule.setAttribute("x2", marker);
      const bucketEnd = Math.min(end, row.at + step);
      const endFormat = formatAt(shortDate, row.at) === formatAt(shortDate, bucketEnd) ? shortTime : dateAndTime;
      when.dateTime = new Date(row.at * 1000).toISOString();
      when.textContent = formatAt(dateAndTime, row.at) + " – " + formatAt(endFormat, bucketEnd);
      const changes = events.get(index) || [];
      eventText.hidden = !changes.length;
      eventText.textContent = changes.map(event => labels[event.host] + " · " + display(event.reason)).join(" · ");
      for (const [i, point] of row.values.entries()) {
        readings[i].textContent = value(point);
        const dot = dots[i];
        if (!dot) continue;
        dot.style.display = Number.isFinite(point) ? "" : "none";
        if (Number.isFinite(point)) {
          dot.setAttribute("cx", marker);
          dot.setAttribute("cy", y(point));
        }
      }
      scrubber.setAttribute("aria-valuenow", index + 1);
      scrubber.setAttribute("aria-valuetext", when.textContent + ", " + series.map((line, i) =>
        line.label + " " + (Number.isFinite(row.values[i]) ? value(row.values[i]) : "unavailable")).join(", "));
    }

    function point(event) {
      const bounds = scrubber.getBoundingClientRect();
      pick(Math.floor((event.clientX - bounds.left) / bounds.width * (end - start) / step), true);
    }
    scrubber.addEventListener("pointermove", point);
    scrubber.addEventListener("pointerdown", point);
    scrubber.addEventListener("keydown", event => {
      const positions = {ArrowLeft: selected - 1, ArrowDown: selected - 1, ArrowRight: selected + 1,
                         ArrowUp: selected + 1, Home: 0, End: rows.length - 1};
      if (!Object.hasOwn(positions, event.key)) return;
      event.preventDefault();
      pick(positions[event.key], true);
    });

    const details = chartTable(name, rows, series, value, container.querySelector("details")?.open ?? false);
    const focused = document.activeElement;
    const restorePlot = container.querySelector(".chart-scrubber") === focused;
    const restoreSummary = container.querySelector("summary") === focused;
    const latest = rows.findLastIndex(row => bars ? row.values[0] > 0 : row.values.some(Number.isFinite));
    pick(remembered ? Math.floor((previous.at - start) / step) : latest);
    container.replaceChildren(readout, frame, eventText, details);
    if (restorePlot) scrubber.focus({preventScroll: true});
    if (restoreSummary) details.querySelector("summary").focus({preventScroll: true});
  }

  function display(value) {
    const text = String(value || "unknown").replaceAll("_", " ").replaceAll("-", " ");
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  async function refreshWorkloads() {
    if (!section) return;
    try {
      const response = await fetch("/api/v1/chat/catalog", {signal: AbortSignal.timeout(4000)});
      if (!response.ok) throw new Error();
      const catalog = await response.json();
      const workloads = {"general-chat": "Chat", coding: "Coding", "paired-coding": "Paired coding",
                         "large-moe": "Large MoE"};
      const items = Object.entries(catalog.aliases).map(([name, status]) =>
        [workloads[name] || display(name), status.reason]);
      if (Object.values(catalog.aliases).some(item => Object.hasOwn(item, "search"))) {
        items.push(["Web search", Object.values(catalog.aliases).some(item => item.search) ? "ready" : "unavailable"]);
      }
      if (catalog.research) items.push(["Deep Research", catalog.research.reason ||
                                                        (catalog.research.available ? "ready" : "unavailable")]);
      if (typeof snapshot?.image_generation === "boolean") {
        items.push(["Image generation", snapshot.image_generation ? "qualified" : "unavailable"]);
      }
      byId("workload-list").replaceChildren(...items.map(([name, reason]) => {
        const row = element("li");
        const status = element("span", display(reason));
        status.className = "state" + (reason === "ready" ? " reporting" : "");
        row.append(element("strong", name), status);
        return row;
      }));
      section.hidden = false;
    } catch {
      byId("workload-list").replaceChildren(element("li", "Workload status unavailable."));
      section.hidden = false;
    }
  }

  function drawUsage(data) {
    const totals = data.buckets.reduce((sum, bucket) => ({
      requests: sum.requests + bucket.requests, completed: sum.completed + bucket.completed,
      failed: sum.failed + bucket.failed,
    }), {requests: 0, completed: 0, failed: 0});
    const active = (data.active.running || 0) + (data.active.preparing || 0) + (data.active.stopping || 0);
    byId("usage-summary").replaceChildren(term("Requests", number.format(totals.requests)),
      term("Completed", number.format(totals.completed)), term("Failed or expired", number.format(totals.failed)),
      term("In progress now", number.format(active), "Queued · " + number.format(data.active.queued || 0)));
    chart(byId("usage-chart"), {
      name: "Requests, completions and failures by submission time",
      start: data.start, end: data.end, step: data.step, bars: true, key: "usage:" + data.step,
      series: [{label: "Requests", style: "chart-total"}, {label: "Completed", style: "chart-completed"},
               {label: "Failed or expired", style: "chart-failed"}, {label: "Other", style: "chart-other"}],
      rows: data.buckets.map(({at, requests, completed, failed}) => ({
        at, values: [requests, completed, failed, Math.max(0, requests - completed - failed)],
      })),
    });
    const rows = data.groups.map(group => {
      const row = element("tr");
      const name = element("th", group.label);
      name.scope = "row";
      row.append(name);
      for (const field of ["requests", "completed", "failed", "measured", "estimated", "unknown"]) {
        row.insertCell().textContent = number.format(group[field]);
      }
      return row;
    });
    if (!rows.length) {
      const row = element("tr");
      row.insertCell().colSpan = 7;
      row.cells[0].textContent = "No recorded requests in this time range.";
      rows.push(row);
    }
    byId("usage-breakdown").tBodies[0].replaceChildren(...rows);
    const seconds = value => value === null ? "—" : number.format(value) + " s";
    byId("request-timing").replaceChildren(term("Oldest queued now", seconds(data.oldest_queued_seconds)),
      ...[["Queue wait", data.queue_wait], ["Published reply ready", data.reply_ready], ["Job duration", data.end_to_end]]
        .map(([label, timing]) => term(label, "p50 " + seconds(timing.p50),
          "p95 " + seconds(timing.p95) + " · " + timing.samples + " samples")));
    usage.hidden = false;
  }

  async function refreshUsage() {
    if (!usage || !request) return;
    const current = ++usageRequest;
    const query = new URLSearchParams({period: byId("usage-period").value, group: byId("usage-group").value});
    const status = byId("usage-report-status");
    try {
      const data = await request("usage-report?" + query);
      if (current !== usageRequest) return;
      usageData = data;
      drawUsage(data);
      drawIncidents();
      status.textContent = "";
    } catch {
      if (current !== usageRequest) return;
      usageData = undefined;
      drawIncidents();
      usage.hidden = true;
      status.textContent = "Usage reports unavailable. The existing accounting counters are below.";
    }
  }

  function drawHistory() {
    if (!historyData) return;
    const {start, end, step, samples, events} = historyData;
    const metric = byId("host-history-metric").value;
    const hosts = metric === "queued" ? ["cluster"] : ["fios-core", "studio-a", "studio-b"];
    const lookup = new Map(samples.map(sample => [sample.host + ":" + sample.at, sample[metric]]));
    const styles = ["chart-core", "chart-edge-a", "chart-edge-b"];
    const series = hosts.map((host, index) => ({label: labels[host], style: styles[index]}));
    const rows = [];
    // A sample exactly on the window boundary belongs to the last visible interval.
    for (let at = start; at < end; at += step) {
      rows.push({at, values: hosts.map(host => (at + step >= end ? lookup.get(host + ":" + end) : undefined)
        ?? lookup.get(host + ":" + at) ?? null)});
    }
    const unit = metric === "ram" || metric === "cpu" ? "%" : "";
    const metricName = byId("host-history-metric").selectedOptions[0].textContent;
    chart(byId("host-history-chart"), {name: metricName + " history", start, end, step, unit, series, rows,
      integer: metric === "queued", key: metric + ":" + step, annotations: events});
    byId("host-history-maintenance").hidden = !events.length;
    byId("host-history-events").replaceChildren(...events.slice(0, 5).map(event =>
      element("li", timestamp(event.at) + " · " + labels[event.host] + " · " + display(event.reason))));
  }

  async function refreshHistory() {
    if (!historyStatus || !request) return;
    const current = ++historyRequest;
    try {
      const data = await request("host-history?period=" + encodeURIComponent(byId("host-history-period").value));
      if (current !== historyRequest) return;
      historyData = data;
      historyStatus.textContent = "";
      drawHistory();
    } catch {
      if (current !== historyRequest) return;
      historyData = undefined;
      byId("host-history-chart").replaceChildren();
      byId("host-history-events").replaceChildren();
      byId("host-history-maintenance").hidden = true;
      historyStatus.textContent = "Resource history unavailable.";
    }
  }

  function drawMaintenance() {
    if (!maintenanceData) return;
    const filter = byId("maintenance-filter").value;
    const records = maintenanceData.history.filter(item => !filter || item.host === filter);
    byId("maintenance-history-status").textContent = records.length ? "" : "No recorded activity for this selection.";
    const expanded = new Set([...maintenance.querySelectorAll("details[open]")].map(row => row.dataset.operation));
    const focused = document.activeElement?.closest("[data-operation]")?.dataset.operation;
    let focusedSummary;
    maintenance.replaceChildren(...records.map(item => {
      const entry = element("li");
      const record = element("details");
      record.dataset.operation = item.id;
      record.open = expanded.has(item.id);
      const summary = element("summary");
      if (item.id === focused) focusedSummary = summary;
      summary.append(element("strong", labels[item.host] + " · " + display(item.action)),
        element("span", display(item.reason)), element("small", timestamp(item.updated)));
      record.append(summary);
      const info = element("dl");
      info.append(term("State", display(item.state)), term("Started", timestamp(item.started)),
        term("Actor", item.actor === "local-operator" ? "Local operator" : item.actor), term("Operation ID", item.id));
      if (item.revision) info.append(term("Signed release ID", item.revision), term("Expected predecessor ID", item.previous));
      record.append(info);
      if (item.events?.length > 1) {
        const events = element("ol");
        events.className = "admin-events";
        for (const event of item.events) {
          events.append(element("li", timestamp(event.at) + " · " + display(event.state) + " · " + display(event.reason)));
        }
        record.append(events);
      }
      entry.append(record);
      return entry;
    }));
    focusedSummary?.focus({preventScroll: true});
    for (const [slot, node] of Object.entries(snapshot?.hosts || {})) {
      const field = document.querySelector('[data-host="' + slot + '"] [data-release-state]');
      if (!field) continue;
      const last = maintenanceData.history.find(item => item.host === slot && ["apply", "rollback"].includes(item.action));
      field.textContent = node.active_artifact ? "Running artifact " + node.active_artifact.slice(0, 12)
        : last ? "Last update · " + display(last.reason) + " · " + timestamp(last.updated) : "Installed release unreported";
    }
    review();
    drawIncidents();
  }

  async function refreshMaintenance() {
    if (!maintenance || !request) return;
    try {
      maintenanceData = await request("maintenance");
      drawMaintenance();
    } catch {
      maintenanceData = undefined;
      byId("maintenance-history-status").textContent = "Maintenance history unavailable.";
      maintenance.replaceChildren();
      drawIncidents();
    }
  }

  function review() {
    const node = byId("release-review");
    if (!node || !snapshot) return;
    const core = byId("release-selection").selectedOptions[0];
    const studio = byId("studio-release-host").value;
    const revision = byId("studio-release-revision").value.trim();
    const action = byId("operations").dataset.reviewTarget;
    const target = action === "studio" ? studio : "fios-core";
    const progress = byId("release-progress");
    const latest = maintenanceData?.history.find(item => item.host === target &&
      ["stage", "apply", "rollback"].includes(item.action));
    progress.hidden = !latest;
    progress.textContent = latest ? labels[target] + " · " + display(latest.action) + " · " + display(latest.state) +
      " · " + display(latest.reason) + " · " + timestamp(latest.updated) : "";
    const selected = action === "studio" ? maintenanceData?.staged.find(item => item.host === studio &&
       item.revision === revision && item.previous === byId("studio-release-previous").value.trim()) : core?.dataset;
    if (!selected) {
      node.textContent = action === "studio" ? "Stage the signed release to verify the component and predecessor."
        : "Select a signed release to review its target and impact.";
      return;
    }
    const component = selected.component;
    const affected = component === "native-controller" ? Object.keys(snapshot.hosts)
      : component === "mlx-runtime" && target !== "fios-core" ? ["studio-a", "studio-b"] : [target];
    const blocked = affected.filter(slot => !snapshot.hosts[slot]?.draining || snapshot.hosts[slot]?.reservation);
    const name = affected.map(slot => labels[slot]).join(", ");
    node.textContent = display(component) + " · " + name + ". " + (blocked.length
      ? "Drain and finish active work on " + blocked.map(slot => labels[slot]).join(", ") + " before applying."
      : "Affected hosts drained. Apply a staged release to start watchdog verification.");
  }

  function drawIncidents() {
    const panel = byId("admin-incidents");
    const incidents = [];
    for (const node of observedHosts) {
      const data = node.observation;
      if (node.state !== "reporting" || !(data?.disk_total_bytes > 0)) continue;
      const fraction = data.disk_free_bytes / data.disk_total_bytes;
      if (fraction < .10 && data.disk_free_bytes < 20 * 1073741824) {
        incidents.push([labels[node.id] + " disk space is low", "#host-" + node.id,
          number.format(data.disk_free_bytes / 1073741824) + " GiB free · " + timestamp(data.sampled_at)]);
      }
    }
    if (usageData?.oldest_queued_seconds >= 60) {
      incidents.push(["Request waiting in queue", "#usage", number.format(usageData.oldest_queued_seconds) + " s"]);
    }
    for (const host of Object.keys(snapshot?.hosts || {})) {
      const latest = maintenanceData?.history.find(item => item.host === host && item.action !== "drain");
      if (latest && ["failed-held", "reverted"].includes(latest.state)) {
        incidents.push([labels[host] + " maintenance needs attention", "#operations",
          display(latest.reason) + " · " + timestamp(latest.updated)]);
      }
    }
    panel.hidden = !incidents.length;
    panel.replaceChildren(...incidents.map(([message, href, detail]) => {
      const row = element("div");
      const link = element("a", message);
      link.href = href;
      row.append(link, document.createTextNode(" · " + detail));
      return row;
    }));
  }

  for (const id of ["usage-period", "usage-group"]) byId(id)?.addEventListener("change", refreshUsage);
  byId("host-history-period")?.addEventListener("change", refreshHistory);
  byId("host-history-metric")?.addEventListener("change", drawHistory);
  byId("maintenance-filter")?.addEventListener("change", drawMaintenance);
  for (const [id, target] of [["operations-releases", "core"], ["studio-releases", "studio"]]) {
    byId(id)?.addEventListener("focusin", () => { byId("operations").dataset.reviewTarget = target; review(); });
    byId(id)?.addEventListener("input", review);
  }

  async function refresh(read, status) {
    request = read;
    snapshot = status;
    // The shared controller has two foreground slots. Keep background reads serial.
    await refreshWorkloads();
    await refreshUsage();
    await refreshHistory();
    await refreshMaintenance();
  }

  return {refresh, review, refreshWorkloads, inventory(hosts) { observedHosts = hosts; drawIncidents(); }};
})();
