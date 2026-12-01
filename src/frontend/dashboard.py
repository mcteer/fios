"""Server-rendered cluster overview and its stylesheet."""

from datetime import datetime, timezone
from html import escape
from pathlib import Path
from string import Template

STATIC = Path(__file__).parent
PAGE = Template((STATIC / "overview.html").read_text(encoding="utf-8"))
STYLE = (STATIC / "style.css").read_bytes()
CHAT_HISTORY = (STATIC / "chat-sidebar.html").read_text(encoding="utf-8")
STATES = {"awaiting": "Awaiting sample", "reporting": "Reporting",
          "stale": "Stale sample", "invalid": "Invalid sample"}
HOST_NAMES = {"fios-core": "core", "studio-a": "edge-a", "studio-b": "edge-b"}


def timestamp(seconds):
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def state_label(host):
    return {"not_enrolled": "Not enrolled", "revoked": "Revoked",
            "unknown": "Telemetry unavailable"}.get(host.get("enrollment"), STATES[host["state"]])


def workspace_links(page, *, chat=True, admin=True):
    """Give every workspace page the same primary destinations."""
    links = []
    if chat:
        local_action = ' id="new"' if page == "/chat" else ""
        links.extend((
            f'<a href="/chat" class="nav-primary new-chat"{local_action}>New Chat</a>',
            '<div class="nav-project-heading">'
            '<button id="sidebar-project-toggle" class="nav-primary" type="button" aria-expanded="true" '
            'aria-controls="sidebar-folders">Projects</button>'
            '<button type="button" id="sidebar-new-project" aria-label="New Project" title="New Project">+</button></div>',
            CHAT_HISTORY,
        ))
    if admin:
        current = ' aria-current="page"' if page == "/cluster" else ""
        links.append(f'<a href="/cluster" class="workspace-admin nav-primary"{current}>Admin</a>')
    toggle = ('<button class="shell-menu" type="button" aria-label="Toggle navigation" aria-expanded="false" '
              'aria-controls="workspace-links">☰</button>' if chat and page != "/chat" else "")
    return toggle + '<nav id="workspace-links" class="workspace-links" aria-label="Workspace navigation">' + "".join(links) + '</nav>'


def gauge(name, title, *, value=None, maximum=None, scale="", reason="Awaiting inventory", unit=""):
    measured = value is not None
    fill = min(100, 100 * value / maximum) if measured else 0
    text = (f"{value:.1f} {unit}" if unit else f"{value:.2f}") if measured else "—"
    hidden = "" if measured else " hidden"
    return (
        f'<div class="host-gauge" data-gauge="{name}"><h4>{title}</h4>'
        '<div class="gauge-dial">'
        '<svg viewBox="0 0 120 65" aria-hidden="true" focusable="false">'
        '<path class="gauge-track" d="M8 60a52 52 0 0 1 104 0"/>'
        '<path data-gauge-fill d="M8 60a52 52 0 0 1 104 0" pathLength="100" '
        f'stroke-dasharray="{fill:g} 100"{hidden}/></svg>'
        f'<span data-gauge-value>{text}</span></div>'
        f'<p data-gauge-caption>{escape(scale if measured else reason)}</p>'
        f'<meter class="workspace-sr" aria-label="{title}" min="0" max="{maximum or 1}"'
        f' aria-valuetext="{escape(text + " · " + scale, quote=True)}"'
        f' value="{min(value, maximum) if measured else 0}"{hidden}></meter></div>'
    )


def render(nodes, now, *, chat=False, pair=None, operations=False, csrf=""):
    cards = []
    for host in nodes:
        name = HOST_NAMES[host["id"]]
        sample = host["observation"]
        fresh = sample if host["state"] == "reporting" else None
        reason = "Inventory sample stale" if sample else "Awaiting inventory"
        cpu_busy = fresh.get("cpu_busy_pct") if fresh else None
        cpu = (gauge("cpu", "CPU busy", value=cpu_busy, maximum=100,
                     scale=f"Load · {fresh['load_1m']:.2f}", unit="%") if cpu_busy is not None else
               gauge("cpu", "CPU load", value=fresh["load_1m"] if fresh else None,
                     maximum=fresh["logical_cpus"] if fresh else None,
                     scale=f"1 min · {fresh['logical_cpus']} logical CPUs" if fresh else "", reason=reason))
        used = fresh.get("memory_used_bytes") if fresh else None
        ram = gauge("ram", "RAM Utilized", value=used / 1024**3 if used is not None else None,
                    maximum=fresh["memory_bytes"] / 1024**3 if used is not None else None,
                    scale=f"Installed RAM · {fresh['memory_bytes'] / 1024**3:.1f} GiB" if fresh else "",
                    reason="Memory usage sample unavailable" if fresh else reason, unit="GiB")
        measurements = "<p class='empty'>No Usable Host Observation</p>"
        if sample:
            values = [
                ("Physical Memory", f"{sample['memory_bytes'] / 1024**3:.1f} GiB"),
                ("Logical CPUs", str(sample["logical_cpus"])),
                ("Load Average (1 min)", f"{sample['load_1m']:.2f}"),
                ("Observed", timestamp(sample["sampled_at"])),
            ]
            measurements = "<dl>" + "".join(
                f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in values
            ) + "</dl>"
        cards.append(
            f"<article data-inventory-host='{escape(host['id'])}' id='host-{escape(host['id'])}' data-hostname='{name}'>"
            f"<header><div><p class='role'>{escape(host['role'])}</p>"
            f"<h3>{name}</h3></div>"
            f"<span data-inventory-state class='state {host['state']}'>{state_label(host)}</span></header>"
            f'<div class="host-gauges">{cpu}{ram}</div>'
            '<div class="host-status"><span data-dispatch class="state" hidden></span>'
            '<span data-pressure class="state" hidden></span></div>'
            '<div class="host-details">'
            f'<div data-native-details>{measurements}</div><dl data-worker-details hidden></dl></div></article>'
        )
    pair_card = ""
    if pair or chat:
        pair = pair or {"state": "unavailable", "reason": "No paired status received", "ranks": []}
        ranks = "".join(
            f"<tr><th scope='row'>{escape(HOST_NAMES.get(rank['slot'], rank['slot']))}</th><td>{escape(rank['phase'].capitalize())}</td>"
            f"<td>{'Current' if rank['fresh'] else 'Unavailable'}</td>"
            f"<td>{escape(rank.get('transport') or '—')}</td></tr>" for rank in pair["ranks"]
        )
        state = escape(pair["state"].replace("_", " ").capitalize())
        reason = escape({"unqualified": "No qualified paired profile", "waiting_capacity": "Waiting for capacity",
                         "ready": "Ready to accept paired work"}.get(pair["reason"], pair["reason"].replace("_", " ")))
        pair_card = ('<section aria-labelledby="pair-title"><article><header><h2 id="pair-title">Paired inference</h2>'
                     f'<span id="pair-state" class="state">{state}</span></header><p id="pair-reason" class="pair-reason">{reason}</p>'
                     '<div class="rank-table"><table aria-label="Studio ranks"><thead><tr>'
                     '<th scope="col">Host</th><th scope="col">Phase</th><th scope="col">Telemetry</th>'
                     f'<th scope="col">Transport</th></tr></thead><tbody id="pair-ranks">{ranks}</tbody></table></div>'
                     '</article></section>')
    count = sum(host["state"] == "reporting" for host in nodes)
    operations_panel = ""
    usage_panel = ""
    history_panel = ""
    if operations:
        hosts = "".join(
            f'<fieldset data-host="{escape(host["id"])}" disabled><legend>{HOST_NAMES[host["id"]]}</legend>'
            '<p data-status>Waiting for reviewed capacity.</p><p data-release-state class="admin-muted"></p>'
            '<button data-action="drain" type="button">Drain</button> '
            '<button data-action="unload" type="button">Unload model</button> '
            '<button data-action="resume" type="button">Resume</button> '
            '<span data-dependency-actions></span></fieldset>'
            for host in nodes
        )
        operations_panel = ('<section aria-labelledby="operations-title"><article id="operations">'
                            '<div class="admin-section-heading"><h2 id="operations-title">Maintenance</h2>'
                            '<p id="operation-snapshot"></p></div>'
                            '<p id="operations-feedback" role="status"></p>'
                            '<h3 class="admin-subheading">Host controls</h3>'
                            f'<div class="maintenance-hosts">{hosts}</div>'
                            '<h3 class="admin-subheading">Software updates</h3>'
                            '<p id="release-review" class="admin-notice">Select a signed update to review its target.</p>'
                            '<p id="release-progress" class="admin-muted" role="status" hidden></p>'
                            '<fieldset id="operations-releases" data-release-host="fios-core" hidden disabled>'
                            '<legend>core signed releases</legend>'
                            '<div class="release-fields"><label>Release and expected predecessor'
                            '<select id="release-selection"></select></label><div class="release-actions">'
                            '<button data-action="stage" type="button">Stage</button> '
                            '<button data-action="apply" type="button">Apply</button> '
                            '<button data-action="rollback" type="button">Roll back</button></div></div></fieldset>'
                            '<fieldset id="studio-releases" hidden disabled><legend>Studio signed releases</legend>'
                            '<div class="release-fields"><label>Studio <select id="studio-release-host"></select></label>'
                            '<label>Release ID '
                            '<input id="studio-release-revision" pattern="[a-f0-9]{64}" maxlength="64" required></label>'
                            '<label>Predecessor ID '
                            '<input id="studio-release-previous" pattern="[a-f0-9]{64}" maxlength="64" required></label>'
                            '<div class="release-actions">'
                            '<button data-action="stage" type="button">Stage</button> '
                            '<button data-action="apply" type="button">Apply</button> '
                            '<button data-action="rollback" type="button">Roll back</button></div></div></fieldset>'
                            '<div class="admin-section-heading admin-log-heading"><h3>Activity history</h3>'
                            '<label>Host <select id="maintenance-filter"><option value="">All hosts</option>'
                            '<option value="fios-core">core</option><option value="studio-a">edge-a</option>'
                            '<option value="studio-b">edge-b</option></select></label></div>'
                            '<p id="maintenance-history-status" role="status"></p><ol id="maintenance-history"></ol>'
                            '</article></section>')
        usage_panel = """<section aria-labelledby="usage" class="usage-panel"><article>
          <div class="admin-section-heading"><div><h2 id="usage">Usage</h2>
          <p class="admin-muted">Activity for the local operator</p></div><div class="admin-filters">
          <label>Time range <select id="usage-period"><option value="1h">Last hour</option>
          <option value="24h" selected>Last 24 hours</option><option value="7d">Last 7 days</option>
          <option value="30d">Last 30 days</option></select></label>
          <label>Group by <select id="usage-group"><option value="workload">Workload</option>
          <option value="model">Model</option><option value="user">User</option></select></label></div></div>
          <p id="usage-report-status" role="status"></p>
          <div id="usage-report" hidden><dl id="usage-summary" class="admin-summary"></dl>
          <div class="admin-chart-panel"><h3>Requests over time</h3>
          <p class="admin-muted">Counted by job submission time. Other includes active and cancelled jobs.</p>
          <div id="usage-chart"></div></div>
          <div class="admin-table-wrap"><table id="usage-breakdown"><caption>Usage breakdown</caption>
          <thead><tr><th scope="col">Group</th><th scope="col">Requests</th><th scope="col">Completed</th>
          <th scope="col">Failed</th><th scope="col">Measured tokens</th><th scope="col">Estimated tokens</th>
          <th scope="col">Unmeasured counts</th></tr></thead><tbody></tbody></table></div>
          <h3 class="admin-subheading">Request timing</h3><dl id="request-timing" class="admin-summary"></dl></div>
          <details class="admin-detail"><summary>Accounting and service counters</summary>
          <p class="usage-window">Last hour unless labeled otherwise</p><dl id="operations-metrics"></dl></details>
          </article></section>"""
        history_panel = """<section aria-labelledby="host-history-title"><article>
          <div class="admin-section-heading"><h2 id="host-history-title">Resource history</h2>
          <div class="admin-filters"><label>Time range <select id="host-history-period"><option value="1h">Last hour</option>
          <option value="24h">Last 24 hours</option></select></label>
          <label>Metric <select id="host-history-metric"><option value="ram">RAM utilized</option>
          <option value="cpu">CPU busy</option><option value="load">CPU load</option>
          <option value="queued">Queued jobs</option></select></label></div></div>
          <p id="host-history-status" role="status"></p><div id="host-history-chart"></div>
          <details id="host-history-maintenance" class="chart-maintenance" hidden>
          <summary>Maintenance markers</summary><ol id="host-history-events" class="admin-events"></ol>
          </details></article></section>"""
    return PAGE.substitute(sidebar_head=(
        f'<meta name="chat-csrf" content="{escape(csrf or "", quote=True)}"><script defer src="/sidebar.js"></script>'
        if chat else ""), cards="".join(cards), reporting=count, total=len(nodes),
                           checked=timestamp(now), pair=pair_card, operations=operations_panel, usage=usage_panel,
                           history=history_panel,
                           workspace_links=workspace_links("/cluster", chat=chat),
                           section_links=('<a href="#pair-title">Paired inference</a>' if pair else "") +
                           ('<a href="#host-history-title">History</a><a href="#usage">Usage</a><a href="#operations">Maintenance</a>'
                           if operations else "")).encode()
