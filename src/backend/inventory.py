"""The configured topology and the v1 native observation contract."""

import json
import math
import os
from pathlib import Path
import re
import stat

NODES = {
    "fios-core": ("Mac mini", "M4 Pro", 24, "Control plane"),
    "studio-a": ("Mac Studio", "M3 Ultra", 256, "Inference worker"),
    "studio-b": ("Mac Studio", "M3 Ultra", 256, "Inference worker"),
}
OBSERVATIONS = Path(".fios/observations")
STALE_AFTER = 30
MAX_BYTES = 4096
FIELDS = {"version", "node", "sampled_at", "memory_bytes", "logical_cpus", "load_1m"}
EXTENDED_FIELDS = {"cpu_busy_pct", "disk_free_bytes", "disk_total_bytes", "swap_used_bytes",
                   "link_rx_bytes_s", "link_tx_bytes_s", "link_errors", "active_artifact"}
OPTIONAL_FIELDS = {"memory_used_bytes"} | EXTENDED_FIELDS


def active_artifact(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) else None


def valid_sample(data, node, now):
    if (not isinstance(data, dict) or not FIELDS <= data.keys() <= FIELDS | OPTIONAL_FIELDS
            or data["node"] != node):
        return False
    for key, lower, upper in (
        ("version", 1, 1), ("sampled_at", 1, now),
        ("memory_bytes", 1, 2**60), ("logical_cpus", 1, 65536),
    ):
        if type(data[key]) is not int or not lower <= data[key] <= upper:
            return False
    load = data["load_1m"]
    if "memory_used_bytes" in data:
        used = data["memory_used_bytes"]
        if type(used) is not int or not 0 <= used <= data["memory_bytes"]:
            return False
    for field in data.keys() & EXTENDED_FIELDS:
        value = data[field]
        if field == "active_artifact":
            if active_artifact(value) is None:
                return False
        elif field == "cpu_busy_pct":
            if type(value) not in (int, float) or not 0 <= value <= 100:
                return False
        elif type(value) is not int or not 0 <= value <= 2**60:
            return False
    if ("disk_free_bytes" in data) != ("disk_total_bytes" in data):
        return False
    if "disk_total_bytes" in data and not data["disk_free_bytes"] <= data["disk_total_bytes"]:
        return False
    return type(load) in (int, float) and 0 <= load <= 1e9 and math.isfinite(load)


def read_node(directory, node, now):
    hardware, chip, ram, role = NODES[node]
    item = dict(id=node, hardware=hardware, chip=chip, configured_gb=ram,
                role=role, state="awaiting", observation=None)
    try:
        fd = os.open(directory / f"{node}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return item
    except OSError:
        return dict(item, state="invalid")
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Expected a regular file")
        payload = os.read(fd, MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("Observation too large")
        data = json.loads(payload)
        if not valid_sample(data, node, now):
            raise ValueError("Invalid observation")
    except (OSError, ValueError, RecursionError):
        return dict(item, state="invalid")
    finally:
        os.close(fd)
    state = "stale" if now - data["sampled_at"] > STALE_AFTER else "reporting"
    return dict(item, state=state, observation=data)


SERVICE_STATES = frozenset({
    "ready", "stopped", "starting", "unknown", "docker_unavailable", "restarting_docker",
    "recovery_failed", "recovery_exhausted", "recovering", "waiting", "dependency_unavailable", "maintenance",
})


def valid_service_report(document, node, now):
    fields = {"version", "node", "sampled_at", "services"}
    if (not isinstance(document, dict) or document.keys() != fields
            or type(document["version"]) is not int or document["version"] != 1 or document["node"] != node
            or type(document["sampled_at"]) is not int or not now - 10 < document["sampled_at"] <= now):
        return False
    services = document["services"]
    allowed = {"orbstack", "management-agent", "preview", "search", "research-reader"} if node == "fios-core" else {"orbstack", "management-agent"}
    return (isinstance(services, dict) and "orbstack" in services and services.keys() <= allowed
            and all(isinstance(state, str) and state in SERVICE_STATES for state in services.values()))


def read_services(directory, node, now):
    try:
        fd = os.open(directory / f"services-{node}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        body = os.read(fd, MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            return None
        document = json.loads(body)
        return document if valid_service_report(document, node, now) else None
    except (OSError, ValueError, RecursionError):
        return None
    finally:
        os.close(fd)
