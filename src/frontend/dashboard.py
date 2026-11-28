"""Server-rendered cluster overview and its stylesheet."""

from datetime import datetime, timezone
from html import escape
from pathlib import Path
from string import Template

STATIC = Path(__file__).parent
PAGE = Template((STATIC / "overview.html").read_text(encoding="utf-8"))
STYLE = (STATIC / "style.css").read_bytes()
STATES = {"awaiting": "Awaiting sample", "reporting": "Reporting",
          "stale": "Stale sample", "invalid": "Invalid sample"}


def timestamp(seconds):
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def state_label(host):
    return {"not_enrolled": "Not enrolled", "revoked": "Revoked",
            "unknown": "Telemetry unavailable"}.get(host.get("enrollment"), STATES[host["state"]])


def render(nodes, now, *, chat=False, pair=None, operations=False):
    cards = []
    for host in nodes:
        sample = host["observation"]
        measurements = "<p class='empty'>No usable host observation.</p>"
        if sample:
            values = [
                ("Physical memory", f"{sample['memory_bytes'] / 1024**3:.1f} GiB"),
                ("Logical CPUs", str(sample["logical_cpus"])),
                ("Load average (1 min)", f"{sample['load_1m']:.2f}"),
                ("Observed", timestamp(sample["sampled_at"])),
            ]
            measurements = "<dl>" + "".join(
                f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in values
            ) + "</dl>"
        cards.append(
            f"<article><header><div><p class='role'>{escape(host['role'])}</p>"
            f"<h2>{escape(host['id'])}</h2></div>"
            f"<span class='state {host['state']}'>{state_label(host)}</span></header>"
            f"<p class='config'>{escape(host['hardware'])} · {escape(host['chip'])} · "
            f"{host['configured_gb']} GB configured</p>{measurements}</article>"
        )
    pair_card = ""
    if pair:
        ranks = "".join(
            f"<li>{escape(rank['slot'])} · {escape(rank['phase'])} · "
            f"{'fresh' if rank['fresh'] else 'telemetry unavailable'}"
            + (f" · {escape(rank['transport'])}" if rank.get("transport") else "") + "</li>"
            for rank in pair["ranks"]
        )
        state = escape(pair["state"].replace("_", " ").capitalize())
        reason = escape(pair["reason"].replace("_", " "))
        pair_card = (f"<section aria-label='Paired inference'><article><h2>Paired inference</h2>"
                     f"<p>{state} · {reason}</p><ul>{ranks}</ul></article></section>")
    count = sum(host["state"] == "reporting" for host in nodes)
    operations_panel = ""
    if operations:
        hosts = "".join(
            f'<fieldset data-host="{escape(host["id"])}" disabled><legend>{escape(host["id"])}</legend>'
            '<p data-status>Waiting for reviewed capacity.</p>'
            '<button data-action="drain" type="button">Drain</button> '
            '<button data-action="unload" type="button">Unload model</button> '
            '<button data-action="resume" type="button">Resume</button> '
            '<span data-dependency-actions></span></fieldset>'
            for host in nodes
        )
        operations_panel = ('<section aria-labelledby="operations-title"><article id="operations">'
                            '<h2 id="operations-title">Cluster operations</h2>'
                            '<p id="operations-feedback" role="status"></p>'
                            f'{hosts}<fieldset id="operations-releases" data-release-host="fios-core" hidden disabled>'
                            '<legend>fios-core signed releases</legend>'
                            '<label for="release-selection">Release and expected predecessor</label> '
                            '<select id="release-selection"></select> '
                            '<button data-action="stage" type="button">Stage</button> '
                            '<button data-action="apply" type="button">Apply</button> '
                            '<button data-action="rollback" type="button">Roll back</button></fieldset>'
                            '<fieldset id="studio-releases" hidden disabled><legend>Studio signed releases</legend>'
                            '<label for="studio-release-host">Studio</label> <select id="studio-release-host"></select> '
                            '<label for="studio-release-revision">Release ID</label> '
                            '<input id="studio-release-revision" pattern="[a-f0-9]{64}" maxlength="64" required> '
                            '<label for="studio-release-previous">Predecessor ID</label> '
                            '<input id="studio-release-previous" pattern="[a-f0-9]{64}" maxlength="64" required> '
                            '<button data-action="stage" type="button">Stage</button> '
                            '<button data-action="apply" type="button">Apply</button> '
                            '<button data-action="rollback" type="button">Roll back</button></fieldset>'
                            '<h3>Last hour</h3><dl id="operations-metrics"></dl></article></section>'
                            '<script src="/operations.js" defer></script>')
    return PAGE.substitute(cards="".join(cards), reporting=count, total=len(nodes),
                           checked=timestamp(now), pair=pair_card, operations=operations_panel,
                           chat='<a href="/chat">Private chat</a> <a href="/projects">Projects</a>' if chat else "").encode()
