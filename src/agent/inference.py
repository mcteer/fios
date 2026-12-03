"""Native runtime lifecycle guards."""

from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
import json
import re
import socket
from threading import Timer
import time

from backend.enrollment import Rejected
from backend.job_ledger import integer, usage_counts
from backend.model_catalog import FLASH_NEXT_INSTRUCT


def monitor_trial(budget, *, deadline, sample, quiescent, wait, stop, reap, clock=time.monotonic):
    """Monitor outside inference. The caller owns the exclusive reservation.

    The callbacks must have bounded deadlines. Reap must confirm quiescence,
    raising on failure so the caller can retain its cleanup hold.
    """
    try:
        while True:
            finished = quiescent()
            capacity = sample()
            now = clock()
            if now >= deadline:
                raise Rejected("trial_deadline", 409)
            budget.check(capacity, now=now, completed=finished)
            if finished:
                return capacity
            wait()
    except BaseException:
        try:
            stop()
        finally:
            reap()
        raise


@dataclass(frozen=True)
class NativeToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class NativeCompletion:
    text: str
    finish_reason: str
    tool_calls: tuple[NativeToolCall, ...]


class ToolCallBuffer:
    """Assemble one native SSE response without accepting undeclared tools."""

    def __init__(self, names):
        self.names = frozenset(names)
        self.calls = []

    def append(self, deltas):
        if not isinstance(deltas, list) or len(deltas) > 16:
            raise ValueError("Invalid tool call delta")
        for delta in deltas:
            if (not isinstance(delta, dict) or delta.keys() - {"index", "id", "type", "function"}
                    or type(delta.get("index")) is not int or not 0 <= delta["index"] < 16
                    or delta["index"] > len(self.calls)
                    or delta.get("type") not in (None, "function")):
                raise ValueError("Invalid tool call index or type")
            if delta["index"] == len(self.calls):
                self.calls.append({"id": "", "name": "", "arguments": ""})
            call = self.calls[delta["index"]]
            identifier = delta.get("id")
            function = delta.get("function") or {}
            if (not isinstance(function, dict) or function.keys() - {"name", "arguments"}
                    or (identifier is not None and (not isinstance(identifier, str)
                        or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier)
                        or call["id"] not in ("", identifier)))):
                raise ValueError("Invalid tool call identity")
            if identifier is not None:
                call["id"] = identifier
            for field, limit in (("name", 64), ("arguments", 16 * 1024)):
                fragment = function.get(field)
                if fragment is not None:
                    if not isinstance(fragment, str) or len(call[field]) + len(fragment) > limit:
                        raise ValueError("Invalid tool call fragment")
                    call[field] += fragment

    def finish(self):
        ids = set()
        results = []
        for call in self.calls:
            if (not call["id"] or call["id"] in ids or call["name"] not in self.names
                    or not isinstance(json.loads(call["arguments"], parse_constant=reject_json_constant), dict)):
                raise ValueError("Invalid tool call")
            ids.add(call["id"])
            results.append(NativeToolCall(**call))
        return tuple(results)


def reject_json_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def read_completion(stream, *, input_limit, output_limit, deadline=None, clock=time.monotonic,
                    on_first_text=None, on_first_generated=None, measure_only=False, reject_truncated=False,
                    require_thinking=False, tool_names=None):
    """Read bounded single-choice SSE into a private full-answer buffer.

    The transport must also enforce a socket read deadline. Return only after
    stop/length and the terminal sentinel. Usage is optional and independent.
    """
    frame_limit = 16 * 1024
    answer_limit = 64 * 1024
    stream_limit = 2 * 1024 * 1024
    total = 0
    answer = bytearray()
    counts = {}
    tools = ToolCallBuffer(tool_names) if tool_names is not None else None
    finished = False
    first_generated = False
    saw_reasoning = False
    while total < stream_limit:
        if deadline is not None and clock() >= deadline:
            raise Rejected("runtime_deadline", 504)
        line = stream.readline(frame_limit + 1)
        total += len(line)
        if not line or len(line) > frame_limit or total > stream_limit or not line.endswith(b"\n"):
            break
        line = line.rstrip(b"\r\n")
        if not line or line.startswith(b":"):
            continue
        if not line.startswith(b"data:"):
            break
        payload = line[5:].lstrip(b" ")
        if payload == b"[DONE]":
            if (reject_truncated or require_thinking) and finished == "length" and not measure_only:
                raise Rejected("publication_withheld", 403)
            # Qualification can measure a full decode budget without treating
            # a reasoning-only run as a publishable answer.
            if require_thinking and not saw_reasoning:
                raise Rejected("runtime_reasoning_channel", 502)
            if tools is not None:
                try:
                    calls = tools.finish()
                except (ValueError, RecursionError):
                    break
                if bool(calls) != (finished == "tool_calls"):
                    break
            if finished and (answer or (tools is not None and calls) or (measure_only and first_generated)):
                text = answer.decode()
                if re.search(r"</?(?:think|reasoning)>", text, re.IGNORECASE):
                    raise Rejected("runtime_reasoning_channel", 502)
                if tools is not None:
                    text = NativeCompletion(text, finished, calls)
                return text, usage_counts(counts, output_limit, input_limit=input_limit)
            break
        try:
            message = json.loads(payload)
            choices = message["choices"]
            if not isinstance(choices, list):
                break
            reported = message.get("usage")
            if reported is not None:
                if not isinstance(reported, dict) or counts:
                    break
                counts.update({
                    direction: {"kind": "measured", "value": reported[name]}
                    for direction, name in (("input", "prompt_tokens"), ("output", "completion_tokens"))
                    if name in reported
                })
            if not choices and reported is not None:
                continue
            if len(choices) != 1 or finished:
                break
            choice = choices[0]
            delta = choice["delta"]
            if not isinstance(delta, dict) or delta.keys() - {
                    "content", "role", "reasoning_content", "reasoning", "tool_calls", "function_call",
                    "tool_call_id", "name"}:
                break
            # The text path continues to reject tool metadata. Only an explicit
            # structured caller supplies the request's declared tool names.
            tool_deltas = delta.get("tool_calls")
            if tool_deltas is not None and tools is not None:
                tools.append(tool_deltas)
            if ((tool_deltas and tools is None) or delta.get("function_call")
                    or delta.get("tool_call_id") is not None or delta.get("name") is not None):
                break
            text = delta.get("content")
            reasoning = (delta.get("reasoning"), delta.get("reasoning_content"))
            if tool_deltas and require_thinking and not saw_reasoning and not any(reasoning):
                raise Rejected("runtime_reasoning_channel", 502)
            if require_thinking:
                # MLX-VLM may mirror a private delta under both compatibility names.
                # Conflicting deltas and transitions back from visible text are invalid.
                if (any(part is not None and not isinstance(part, str) for part in reasoning)
                        or (all(reasoning) and reasoning[0] != reasoning[1])
                        or (answer and any(reasoning))
                        or (text and not (saw_reasoning or any(reasoning)))):
                    raise Rejected("runtime_reasoning_channel", 502)
                saw_reasoning = saw_reasoning or any(reasoning)
            channels = (text, *reasoning)
            if not first_generated and any(isinstance(item, str) and item for item in channels):
                first_generated = True
                if on_first_generated is not None:
                    on_first_generated()
            if text is not None:
                if not isinstance(text, str):
                    break
                if text and not answer and on_first_text is not None:
                    on_first_text()
                answer.extend(text.encode())
                if len(answer) > answer_limit:
                    break
            reason = choice.get("finish_reason")
            if reason is not None:
                if reason not in ("stop", "length") and not (tools is not None and reason == "tool_calls"):
                    break
                finished = reason
        except Rejected:
            raise
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            break
    raise Rejected("runtime_stream_invalid", 502)


def generate_text(port, messages, *, measure_only=False, **settings):
    """Run a publishable request or a diagnostics-only native decode probe."""
    if not isinstance(messages, list) or not 1 <= len(messages) <= 128:
        raise Rejected("invalid")
    for message in messages:
        if (not isinstance(message, dict) or message.keys() != {"role", "content"}
                or message["role"] not in ("system", "user", "assistant")
                or not isinstance(message["content"], str)
                or len(message["content"]) > 64 * 1024):
            raise Rejected("invalid")
    if measure_only:
        return _mlx_completion(port, messages, measure_only=True, **settings)

    from .harness import run_text

    return run_text(messages, lambda transcript: _mlx_completion(port, transcript, **settings))


def generate_tool_completion(port, messages, tools, **settings):
    """Send prevalidated messages and tool definitions to the native runtime.

    Callers must include tools in the pinned-template token count and retain
    the execution grant through publication. This adapter never runs tools.
    """
    if not isinstance(tools, list) or not 1 <= len(tools) <= 32:
        raise Rejected("invalid_tools")
    names = set()
    for entry in tools:
        if (not isinstance(entry, dict) or entry.keys() != {"type", "function"}
                or entry["type"] != "function" or not isinstance(entry["function"], dict)):
            raise Rejected("invalid_tools")
        definition = entry["function"]
        name = definition.get("name")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
                or name in names or definition.keys() - {"name", "description", "parameters"}
                or not isinstance(definition.get("description", ""), str)
                or not isinstance(definition.get("parameters"), dict)):
            raise Rejected("invalid_tools")
        names.add(name)
    return _mlx_completion(port, messages, tools=tools, tool_names=names, **settings)


def _mlx_completion(port, messages, *, input_limit, output_limit, timeout, on_first_text=None,
                  temperature=0, local_model=None, on_first_generated=None, measure_only=False, reject_truncated=False,
                  enable_thinking=False, thinking=None, tools=None, tool_names=None, sampling=None):
    """Call only the worker's preconfigured loopback endpoint.

    The caller must tokenize the pinned template and hold a current grant before
    using this adapter. A network timeout does not certify process quiescence.
    """
    integer(port, 1, 65535)
    integer(input_limit, 1, 1_000_000)
    integer(output_limit, 1, 1_000_000)
    if (not isinstance(messages, list) or not 1 <= len(messages) <= 128
            or type(timeout) not in (int, float) or not 0 < timeout <= 3600
            or type(temperature) not in (int, float) or not 0 <= temperature <= 2):
        raise Rejected("invalid")
    request = dict(messages=messages, max_tokens=output_limit, stream=True, temperature=temperature,
                   stream_options={"include_usage": True})
    if sampling is not None:
        if sampling != FLASH_NEXT_INSTRUCT or temperature != 0.7 or enable_thinking or thinking is not None:
            raise Rejected("invalid_sampling")
        request.update(top_p=0.80, top_k=20, min_p=0.0, presence_penalty=1.5,
                       repetition_penalty=1.0, enable_thinking=False)
    if tools is not None:
        request["tools"] = tools
    if enable_thinking:
        request["chat_template_kwargs"] = {"enable_thinking": True}
    if thinking is not None:
        effort, budget = thinking
        request.update(enable_thinking=True, reasoning_effort=effort, thinking_budget=budget)
    if local_model is not None:
        # MLX-VLM requires its model field. The worker supplies only the
        # independently verified local directory from native configuration.
        if not isinstance(local_model, str) or not local_model.startswith("/"):
            raise Rejected("invalid")
        request["model"] = local_model
    body = json.dumps(request, allow_nan=False).encode("ascii")
    if len(body) > 256 * 1024:
        raise Rejected("too_large", 413)
    deadline = time.monotonic() + timeout
    client = HTTPConnection("127.0.0.1", port, timeout=timeout)
    timer = None
    try:
        client.connect()
        connection = client.sock

        def interrupt():
            # Shut down the captured socket even if HTTPConnection has handed it
            # off to the response reader. This also bounds a trickled header.
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = Timer(max(0, deadline - time.monotonic()), interrupt)
        timer.start()
        client.request("POST", "/v1/chat/completions", body,
                       {"Content-Type": "application/json", "Accept": "text/event-stream"})
        with client.getresponse() as response:
            media = (response.getheader("Content-Type") or "").split(";", 1)[0].strip()
            if response.status != 200 or media != "text/event-stream":
                raise Rejected("runtime_unavailable", 502)
            return read_completion(response, input_limit=input_limit, output_limit=output_limit,
                                   deadline=deadline, on_first_text=on_first_text, reject_truncated=reject_truncated,
                                   on_first_generated=on_first_generated, measure_only=measure_only,
                                   require_thinking=enable_thinking or thinking is not None, tool_names=tool_names)
    except (OSError, HTTPException):
        raise Rejected("runtime_unavailable", 502) from None
    finally:
        if timer is not None:
            timer.cancel()
            timer.join()
        client.close()
