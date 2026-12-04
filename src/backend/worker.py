"""Send native observations to the approved Mini over mutual TLS."""

import http.client
import json
import os
import random
import re
import socket
import ssl
import time

from .inventory import EXTENDED_FIELDS, active_artifact, read_services
from .machine_tls import context, management_address
from .wire import read_reply


class CoreConnection(http.client.HTTPConnection):
    def __init__(self, address, port, server_name, tls, *, timeout=2):
        super().__init__(address, port, timeout=timeout)
        self.server_name, self.tls = server_name, tls

    def connect(self):
        with socket.create_connection((self.host, self.port), self.timeout) as raw:
            self.sock = self.tls.wrap_socket(raw, server_hostname=self.server_name)


class Reporter:
    def __init__(self, node, address, port, server_name, tls, *, observations=None, operation_relay=None,
                 release_relay=None, capacity_reporting=False):
        self.node = node
        self.target = address, port, server_name, tls
        self.session = None
        self.sequence = 0
        self.report_memory_usage = True
        self.report_extended_metrics = True
        self.observations = observations
        self.operation_relay = operation_relay
        self.release_relay = release_relay
        self.capacity_reporting = capacity_reporting

    def request(self, path, body, *, timeout=2):
        connection = CoreConnection(*self.target, timeout=timeout)
        try:
            deadline = time.monotonic() + timeout
            connection.request("POST", path, json.dumps(body, allow_nan=False).encode("ascii"),
                               {"Content-Type": "application/json", "Connection": "close"})
            limit = 4096
            if path in ("/v1/inference/art-composition-input", "/v1/inference/art-reference-input"):
                from .art_transfer import ART_FRAME_LIMIT

                limit = ART_FRAME_LIMIT
            elif path == "/v1/inference/coding-image":
                from .coding_image_transfer import IMAGE_PAGE_BYTES

                limit = IMAGE_PAGE_BYTES + 512
            return read_reply(connection.sock, deadline, limit)
        finally:
            connection.close()

    def report(self, observe, *, retry_session=True):
        if self.session is None:
            status, reply = self.request("/v1/sessions", {"node": self.node, "version": 1})
            if status != 201:
                return False
            data = json.loads(reply)
            if not (isinstance(data, dict) and data.keys() == {"version", "session"}
                    and type(data["version"]) is int and data["version"] == 1
                    and isinstance(data["session"], str)
                    and re.fullmatch(r"[a-f0-9]{32}", data["session"])):
                raise ValueError("Invalid session reply")
            self.session = data["session"]
            self.sequence = 0
            self.report_memory_usage = True
            self.report_extended_metrics = True
        self.sequence += 1
        report = dict(observe(self.node), session=self.session, sequence=self.sequence)
        artifact = active_artifact(os.environ.get("FIOS_ACTIVE_ARTIFACT"))
        if artifact:
            report["active_artifact"] = artifact
        if not self.report_memory_usage:
            report.pop("memory_used_bytes", None)
        if not self.report_extended_metrics:
            for field in EXTENDED_FIELDS:
                report.pop(field, None)
        status, reply = self.request("/v1/heartbeats", report)
        if status == 400 and reply == b'{"reason": "invalid"}' and report.keys() & EXTENDED_FIELDS:
            for field in EXTENDED_FIELDS:
                report.pop(field, None)
            status, reply = self.request("/v1/heartbeats", report)
            if status in (204, 400):
                self.report_extended_metrics = False
        if status == 400 and reply == b'{"reason": "invalid"}' and "memory_used_bytes" in report:
            # A controller rollback can restore the original heartbeat schema.
            del report["memory_used_bytes"]
            status, reply = self.request("/v1/heartbeats", report)
            if status == 204:
                self.report_memory_usage = False
        if status == 409 and reply == b'{"reason": "session"}':
            self.session = None
            if retry_session:
                return self.report(observe, retry_session=False)
        if status == 204 and self.observations:
            services = read_services(self.observations, self.node, int(time.time()))
            if services:
                try:
                    self.report_services(services)
                except (OSError, ValueError, http.client.HTTPException):
                    # An unavailable dependency report cannot invalidate an
                    # already accepted heartbeat. The old report ages out.
                    pass
        if status == 204:
            from .host_agent import attest_readiness

            attest_readiness()
        return status == 204

    def report_services(self, services):
        from .operation_mailbox import read_frame

        payload = dict(version=1, node=self.node, session=self.session, sequence=self.sequence, report=services)
        if self.operation_relay:
            _, receipts = self.operation_relay
            receipt = read_frame(receipts / "dependency-receipt.json")
            fields = receipt.get("data") if receipt else None
            if isinstance(fields, dict) and fields.get("session") == self.session:
                payload["receipt"] = receipt
        if self.release_relay:
            release = read_frame(self.release_relay[1] / "release-receipt.json")
            if release:
                payload["release_receipt"] = release
        status, response = self.request("/v1/jobs/services", payload)
        if status == 200 and (self.operation_relay or self.release_relay):
            from .host_agent import publish_document
            from .heartbeat import json_object

            result = json_object(response)
            for name, filename, channel in (("retry", "dependency-retry.json", self.operation_relay),
                                            ("release", "release-command.json", self.release_relay)):
                command = result.get(name)
                if channel and isinstance(command, dict):
                    publish_document(channel[0], filename, command)

    def run(self, observe):
        backoff = 1
        last_reason = None
        while True:
            try:
                ok = self.report(observe)
                if ok and self.capacity_reporting:
                    self.report_capacity(observe)
                reason = None if ok else "core-rejected"
            except ssl.SSLError:
                reason = "tls"
            except (OSError, ValueError, http.client.HTTPException) as error:
                # Keep transport diagnostics useful without logging exception
                # text, which can contain paths or endpoint details.
                code = getattr(error, "errno", None)
                suffix = f" errno={code}" if type(code) is int else ""
                reason = f"transport-or-sample {type(error).__name__}{suffix}"
            if reason != last_reason:
                print("worker " + (reason or "reporting"), flush=True)
                last_reason = reason
            if reason is None:
                backoff = 1
                time.sleep(5)
            else:
                time.sleep(min(5, backoff + random.uniform(0, 0.25)))
                backoff = min(5, backoff * 2)

    def report_capacity(self, observe):
        from agent.macos_memory import headroom

        sample = observe(self.node)
        available, pressure = headroom(sample["memory_bytes"])
        self.request("/v1/jobs/capacity", dict(
            version=1, node=self.node, session=self.session, sequence=self.sequence,
            sampled_at=sample["sampled_at"], available_bytes=available, resident_revision=None, pressure=pressure,
        ))


def from_args(args):
    if args.node not in ("studio-a", "studio-b"):
        raise ValueError("Only configured Studio workers may report remotely")
    if not all((args.server_name, args.ca, args.cert, args.key)):
        raise ValueError("Worker TLS configuration is incomplete")
    address = management_address(args.remote, args.test_loopback)
    if args.test_loopback and address != "127.0.0.1":
        raise ValueError("Test worker requires loopback")
    if not args.test_loopback and args.port != 8742:
        raise ValueError("Unexpected management port")
    requests = getattr(args, "operation_requests", None)
    relay = (requests, args.operation_receipts) if requests else None
    release_requests = getattr(args, "release_requests", None)
    release = (release_requests, args.release_receipts) if release_requests else None
    return Reporter(args.node, address, args.port, args.server_name,
                    context(args.ca, args.cert, args.key), observations=getattr(args, "directory", None),
                    operation_relay=relay, release_relay=release,
                    capacity_reporting=getattr(args, "operations_capacity", False))
