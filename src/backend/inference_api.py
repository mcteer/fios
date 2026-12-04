"""Opt-in loopback OpenAI-compatible text API for qualified Studio aliases."""

import argparse
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
from select import select
from threading import BoundedSemaphore
import time

from . import coding_completion
from .coding_images import MAX_IMAGES, MAX_IMAGE_BYTES, MAX_IMAGE_REFERENCES, validate_parts
from .chat_bridge import BridgeError, ChatBridge
from .enrollment import Rejected

ALIASES = ("coding", "paired-coding", "large-moe", *coding_completion.STUDIO_MODELS)
ACTIVE = {"active", "queued", "preparing", "running"}
COMPLETE = {"succeeded", "completed"}


def completion_request(body):
    options = body.get("stream_options", {}) if isinstance(body, dict) else None
    if (not isinstance(body, dict)
            or body.keys() - {"model", "messages", "stream", "stream_options", "store",
                              "max_tokens", "max_completion_tokens", "tools"}
            or type(body.get("stream", False)) is not bool
            or not isinstance(options, dict) or options.keys() - {"include_usage"}
            or type(options.get("include_usage", False)) is not bool):
        raise BridgeError("unsupported_request", 400)
    if body.get("model") not in ALIASES:
        raise BridgeError("model_not_found", 404)
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > 128:
        raise BridgeError("invalid_messages", 400)
    image_request = any(
        isinstance(message, dict) and isinstance(message.get("content"), list)
        and any(isinstance(part, dict) and part.get("type") == "image_url" for part in message["content"])
        for message in messages
    )
    structured = "tools" in body or image_request
    if structured and body["model"] not in ("coding", *coding_completion.STUDIO_MODELS):
        raise BridgeError("model_tools_unavailable", 400)
    fields = {"role", "content"}
    if structured:
        fields.update({"tool_calls", "tool_call_id"})
    normalized = []
    image_count = 0
    image_urls = set()
    for message in messages:
        if (not isinstance(message, dict) or message.keys() - fields
                or not {"role", "content"} <= message.keys()
                or message["role"] not in ("system", "developer", "user", "assistant", "tool")):
            raise BridgeError("invalid_messages", 400)
        content = message["content"]
        if isinstance(content, list) and content and all(
            isinstance(part, dict) and part.keys() == {"type", "text"}
            and part["type"] == "text" and isinstance(part["text"], str) for part in content
        ):
            content = "".join(part["text"] for part in content)
        elif isinstance(content, list) and any(isinstance(part, dict) and part.get("type") == "image_url"
                                               for part in content):
            image_count += validate_parts(content, message["role"])
            image_urls.update(part["image_url"]["url"] for part in content if part["type"] == "image_url")
            if image_count > MAX_IMAGE_REFERENCES or len(image_urls) > MAX_IMAGES:
                raise BridgeError("too_many_images", 413)
            normalized.append(message)
            continue
        if not (structured and content is None and "tool_calls" in message) and (
            not isinstance(content, str) or "\0" in content
        ):
            raise BridgeError("invalid_messages", 400)
        role = "system" if structured and message["role"] == "developer" else message["role"]
        normalized.append({**message, "role": role, "content": content})
    messages = normalized
    if not structured and (any(item["role"] == "tool" for item in messages)
                           or messages[-1]["role"] != "user" or not messages[-1]["content"].strip()):
        raise BridgeError("invalid_messages", 400)
    payload = None
    if structured:
        payload = {"messages": messages, "tools": body.get("tools", [])}
        if not image_count:
            coding_completion.request(payload)
        payload["messages"] = coding_completion.normalize_messages(messages)
        prompt = ""
    else:
        prompt = messages[0]["content"] if len(messages) == 1 else (
            "Respond to the final user message in this conversation transcript:\n"
            + json.dumps(messages, ensure_ascii=True)
        )
    prompt.encode("utf-8")
    limits = [body[key] for key in ("max_tokens", "max_completion_tokens") if key in body]
    if (len(limits) > 1 or any(type(limit) is not int or limit < 1 for limit in limits)
            or body.get("store", False) is not False):
        raise BridgeError("unsupported_request", 400)
    return body["model"], prompt, body.get("stream", False), options.get("include_usage", False), (
        limits[0] if limits else None
    ), messages, payload


class InferenceServer(ThreadingHTTPServer):
    def __init__(self, port, bridge, token=None):
        self.bridge = bridge
        self.authorization = (("Bearer " + token).encode("ascii") if token else None)
        self.slots = BoundedSemaphore(2)
        super().__init__(("127.0.0.1", port), InferenceHandler)

    def process_request(self, request, address):
        # Bound even clients that connect and never finish their HTTP headers.
        if not self.slots.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            request.settimeout(5)
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class InferenceHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def headers_for(self, status, content_type, length=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.headers_for(status, "application/json", len(data))
        self.wfile.write(data)

    def authorized(self):
        hosts = {f"{host}:{self.server.server_port}" for host in ("127.0.0.1", "localhost")}
        supplied_hosts = self.headers.get_all("Host", [])
        if self.headers.get("Origin") is not None or len(supplied_hosts) != 1 or supplied_hosts[0] not in hosts:
            raise BridgeError("forbidden", 403)
        values = self.headers.get_all("Authorization", [])
        if self.server.authorization is not None and (
                len(values) != 1 or not compare_digest(values[0].encode("latin-1"), self.server.authorization)):
            raise BridgeError("unauthorized", 401)

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def call(self, action, data):
        return self.server.bridge.call("inference-api-" + action, data)

    def route(self, method):
        try:
            self.authorized()
            if method == "GET" and self.path == "/v1/models":
                catalog = self.call("catalog", {})
                self.reply(200, {"object": "list", "data": [
                    {"id": alias, "object": "model", "owned_by": "fios", "created": 0}
                    for alias in ALIASES if catalog["aliases"].get(alias, {}).get("available")
                ]})
            elif method == "POST" and self.path == "/v1/chat/completions":
                lengths = self.headers.get_all("Content-Length", [])
                if (self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1
                        or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 8):
                    raise BridgeError("invalid_length", 400)
                length = int(lengths[0])
                if not 1 <= length <= coding_completion.STUDIO_REQUEST_BYTES + MAX_IMAGES * 4 * ((MAX_IMAGE_BYTES + 2) // 3):
                    raise BridgeError("invalid_length", 413)
                if self.headers.get_content_type() != "application/json":
                    raise BridgeError("invalid_content_type", 415)
                try:
                    request = completion_request(coding_completion.decode(self.rfile.read(length)))
                    payload = request[-1]
                    if (length > coding_completion.STUDIO_REQUEST_BYTES
                            and not (payload and any(isinstance(message["content"], list)
                                                     for message in payload["messages"]))):
                        raise BridgeError("invalid_length", 413)
                except Rejected as error:
                    raise BridgeError(error.reason, error.status) from None
                except (ValueError, RecursionError) as error:
                    if isinstance(error, BridgeError):
                        raise
                    raise BridgeError("invalid_json", 400) from None
                self.complete(*request)
            else:
                raise BridgeError("not_found", 404)
        except BridgeError as error:
            self.reply(error.status, {"error": {"message": str(error), "code": str(error)}})
        except OSError:
            pass

    def event(self, payload):
        data = payload if isinstance(payload, str) else json.dumps(payload)
        self.wfile.write(b"data: " + data.encode() + b"\n\n")

    def complete(self, alias, prompt, stream, include_usage, limit, messages, payload):
        catalog = self.call("catalog", {})
        entry = catalog["aliases"].get(alias, {})
        target = coding_completion.STUDIO_MODELS.get(alias)
        # The prior tool turn can publish before the worker releases its hold.
        # Let the native scheduler queue the next turn on the same Studio.
        reason = entry.get("reason")
        if reason != "ready" and not (target and entry.get("available") is True and reason == "occupied"):
            raise BridgeError("model_unavailable", 503)
        if payload is not None and entry.get("structured_tools") is not True:
            raise BridgeError("model_tools_unavailable", 503)
        images = payload is not None and any(isinstance(m["content"], list) for m in payload["messages"])
        if images and entry.get("studio_vision") is not True:
            raise BridgeError("model_vision_unavailable", 400)
        if payload is None and entry.get("studio_policy") is True:
            try:
                payload = {"messages": coding_completion.normalize_messages(messages), "tools": []}
                coding_completion.request(payload)
            except Rejected as error:
                raise BridgeError(error.reason, error.status) from None
            prompt = ""
        if limit is not None and (entry.get("output") is None or limit < entry["output"]):
            raise BridgeError("unsupported_output_limit", 400)
        conversation = self.call("create", {"key": secrets.token_hex(16)})["id"]
        job = None
        terminal = False
        started = False
        identity = {"id": "chatcmpl-" + secrets.token_hex(16), "model": alias, "created": int(time.time())}

        def chunk(delta, finish=None):
            self.event({**identity, "object": "chat.completion.chunk", "choices": [
                {"index": 0, "delta": delta, "finish_reason": finish}
            ]})

        try:
            if images:
                staged = {}
                for message in payload["messages"]:
                    if isinstance(message["content"], list):
                        for index, part in enumerate(message["content"]):
                            if part["type"] != "image_url":
                                continue
                            url = part["image_url"]["url"]
                            if url not in staged:
                                staged[url] = {"type": "coding_image", **self.call("image", {
                                    "id": conversation, "url": url,
                                })}
                            message["content"][index] = staged[url]
                coding_completion.request(payload, staged_images=True)
            job = self.call("submit", {
                "id": conversation, "key": secrets.token_hex(16), "incarnation": catalog["incarnation"],
                "parent": None, "alias": "coding" if target else alias, "prompt": prompt, "inventory": False,
                **({"coding_slot": target} if target else {}),
                **({"coding_request": payload} if payload is not None else {}),
            })["job"]
            ticket = None
            deadline = time.monotonic() + 905
            busy_polls = 0
            while time.monotonic() < deadline:
                try:
                    ticket = self.call("stream", {"id": conversation, "job": job, "ticket": ticket})["ticket"]
                    turns = self.call("conversation", {
                        "id": conversation, "alias": "coding" if target else alias,
                    })["turns"]
                except BridgeError as error:
                    if error.status != 503 or str(error) != "store_busy" or busy_polls >= 3:
                        raise
                    # Polls may collide with a worker committing its result.
                    # A busy transaction has rolled back, so the ticket stays valid.
                    busy_polls += 1
                    if select([self.connection], [], [], 0.2)[0]:
                        return
                    continue
                busy_polls = 0
                turn = next((turn for turn in turns if turn["job"] == job), None)
                if turn is None:
                    raise BridgeError("job_unavailable", 503)
                state = turn["state"]
                if state not in ACTIVE:
                    terminal = True
                    if state not in COMPLETE or not turn["answer"]:
                        raise BridgeError("completion_unavailable", 503)
                    break
                if stream and not started:
                    self.headers_for(200, "text/event-stream")
                    started = True
                    chunk({"role": "assistant"})
                if stream:
                    self.wfile.write(b": waiting\n\n")
                # The closed connection or pipelined input both end this
                # single-request session while the native job is still active.
                if select([self.connection], [], [], 0.5)[0]:
                    return
            else:
                raise BridgeError("completion_timeout", 504)
            answer = turn["answer"]
            calls = []
            finish = "stop"
            if payload is not None:
                try:
                    result = coding_completion.result(
                        coding_completion.decode(answer), coding_completion.request(payload, staged_images=images)
                    )
                except Rejected:
                    raise BridgeError("invalid_coding_result", 502) from None
                answer, calls, finish = result["content"], result["tool_calls"], result["finish_reason"]
            usage = turn.get("usage") or {}
            counts = {}
            measured = {
                key: usage[key]["value"] for key in ("input", "output")
                if isinstance(usage.get(key), dict) and usage[key].get("kind") == "measured"
                and type(usage[key].get("value")) is int
            }
            if len(measured) == 2:
                counts = {"prompt_tokens": measured["input"], "completion_tokens": measured["output"],
                          "total_tokens": measured["input"] + measured["output"]}
            if stream:
                if not started:
                    self.headers_for(200, "text/event-stream")
                    started = True
                    chunk({"role": "assistant"})
                for offset in range(0, len(answer), 1024):
                    chunk({"content": answer[offset:offset + 1024]})
                if calls:
                    chunk({"tool_calls": [{"index": index, **call} for index, call in enumerate(calls)]})
                chunk({}, finish)
                if include_usage and counts:
                    self.event({**identity, "object": "chat.completion.chunk", "choices": [], "usage": counts})
                self.event("[DONE]")
            else:
                response = {**identity, "object": "chat.completion", "choices": [{
                    "index": 0, "message": {"role": "assistant", "content": answer or None,
                                            **({"tool_calls": calls} if calls else {})},
                    "finish_reason": finish,
                }]}
                if counts:
                    response["usage"] = counts
                self.reply(200, response)
        except BridgeError as error:
            if not started:
                raise
            self.event({"error": {"message": str(error), "code": str(error)}})
        finally:
            if job and not terminal:
                self.cleanup("stop", {"job": job})
            self.cleanup("delete", {"id": conversation})

    def cleanup(self, action, data):
        try:
            self.call(action, data)
        except BridgeError:
            # The native attachment deadline still fences abandoned jobs.
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8751)
    parser.add_argument("--bridge-port", type=int, required=True)
    parser.add_argument("--bridge-key", type=Path, required=True)
    args = parser.parse_args()
    token = os.environ.get("FIOS_INFERENCE_API_KEY")
    if token is not None and (len(token) != 64 or any(character not in "0123456789abcdef" for character in token)):
        parser.error("FIOS_INFERENCE_API_KEY must contain a 32-byte hex token when supplied")
    bridge = ChatBridge(args.bridge_port, args.bridge_key)
    if token is not None and compare_digest(token, bridge.token):
        parser.error("The API token and native bridge key must be independent")
    with InferenceServer(args.port, bridge, token) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
